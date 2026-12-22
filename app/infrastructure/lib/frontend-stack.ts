/**
 * S3 + CloudFront stack for serving the frontend
 * Routes /api/* to API Gateway, everything else to S3
 */

import * as cdk from 'aws-cdk-lib';
import * as s3 from 'aws-cdk-lib/aws-s3';
import * as cloudfront from 'aws-cdk-lib/aws-cloudfront';
import * as origins from 'aws-cdk-lib/aws-cloudfront-origins';
import * as s3deploy from 'aws-cdk-lib/aws-s3-deployment';
import * as apigwv2 from 'aws-cdk-lib/aws-apigatewayv2';
import * as acm from 'aws-cdk-lib/aws-certificatemanager';
import * as route53 from 'aws-cdk-lib/aws-route53';
import * as targets from 'aws-cdk-lib/aws-route53-targets';
import { Construct } from 'constructs';
import { AppConfig } from './config';
import { SiteWebAcl } from './waf/site-web-acl';
import { SiteResponseHeadersPolicy } from './headers/site-response-headers-policy';
import { WafAlarms } from './waf/waf-alarms';
import { SPA_REWRITE_FUNCTION_CODE } from './edge/spa-rewrite';
import { StagingGate } from './edge/staging-gate';
import * as path from 'path';

export interface FrontendStackProps extends cdk.StackProps {
  api: apigwv2.HttpApi;
}

export class FrontendStack extends cdk.Stack {
  public readonly distribution: cloudfront.Distribution;

  constructor(scope: Construct, id: string, config: AppConfig, props: FrontendStackProps) {
    super(scope, id, props);

    // S3 bucket for frontend static files
    const bucket = new s3.Bucket(this, 'FrontendBucket', {
      removalPolicy: cdk.RemovalPolicy.DESTROY,
      autoDeleteObjects: true,
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
    });

    // API Gateway (HTTP API v2) origin for /api/* requests.
    // The $default auto-deploy stage has no URL path prefix, so there's no
    // originPath — unlike RestApi v1, which needed /prod.
    const apiOrigin = new origins.HttpOrigin(
      `${props.api.apiId}.execute-api.${this.region}.amazonaws.com`,
      {
        protocolPolicy: cloudfront.OriginProtocolPolicy.HTTPS_ONLY,
      }
    );

    // S3 origin for frontend assets
    const s3Origin = origins.S3BucketOrigin.withOriginAccessControl(bucket);

    // Hosted zone for the custom domain. fromLookup resolves the zone by
    // name at synth time and caches it in cdk.context.json (committed).
    // Requires the deploy role to have route53:ListHostedZonesByName +
    // route53:GetHostedZone.
    const hostedZone = config.domain
      ? route53.HostedZone.fromLookup(this, 'HostedZone', {
          domainName: config.domain.hostedZoneName,
        })
      : undefined;

    // ACM certificate for CloudFront (must be in us-east-1). Prod pins an
    // existing certificate by ARN; a stage without one (staging) gets a
    // DNS-validated certificate that CloudFormation validates in the
    // hosted zone itself.
    let certificate: acm.ICertificate | undefined;
    if (config.domain?.certificateArn) {
      certificate = acm.Certificate.fromCertificateArn(this, 'SiteCertificate', config.domain.certificateArn);
    } else if (config.domain && hostedZone) {
      certificate = new acm.Certificate(this, 'ManagedSiteCertificate', {
        domainName: config.domain.domainName,
        validation: acm.CertificateValidation.fromDns(hostedZone),
      });
    }

    // Edge WAF (Phase 5b). Rate limits + AWS managed common rules.
    // Off by default on every stage, prod included: WAF standing fees
    // are ~$8/mo per stage ($5 ACL + $1/rule) regardless of traffic,
    // and in 60 days on prod neither rate limit fired once (2026-12
    // cost audit). WAF_ENABLED=true turns it back on. While it is off
    // nothing in this repo rate-limits the API per IP.
    // Strict on purpose: `1` or `yes` must not deploy without a WAF.
    const wafFlag = (process.env.WAF_ENABLED ?? '').toLowerCase();
    if (wafFlag && wafFlag !== 'true' && wafFlag !== 'false') {
      throw new Error(`WAF_ENABLED must be 'true' or 'false', got '${process.env.WAF_ENABLED}'`);
    }
    const wafEnabled = wafFlag === 'true';
    const siteWebAcl = wafEnabled
      ? new SiteWebAcl(this, 'EdgeAcl', {
          stage: config.stage,
          botControlEnabled: (process.env.WAF_BOT_CONTROL_ENABLED ?? 'false').toLowerCase() === 'true',
          readRateLimit: process.env.WAF_READ_RATE_LIMIT ? Number(process.env.WAF_READ_RATE_LIMIT) : undefined,
          authRateLimit: process.env.WAF_AUTH_RATE_LIMIT ? Number(process.env.WAF_AUTH_RATE_LIMIT) : undefined,
        })
      : undefined;

    // Phase 5d: CSP + HSTS + frame-ancestors etc. Applied to every
    // behavior so a misrouted request can't dodge the headers.
    // CSP_DISABLED=true bypasses (debug knob — should never be set
    // in deploy environments; if a CSP rule is blocking a real
    // feature, fix the directive in the construct, don't disable
    // wholesale).
    const responseHeadersPolicy = (process.env.CSP_DISABLED ?? '').toLowerCase() === 'true'
      ? undefined
      : new SiteResponseHeadersPolicy(this, 'SecHeaders', { stage: config.stage }).policy;

    // Phase 5f: CloudWatch alarms on the WAF rules. Opt-out via
    // WAF_ALARMS_ENABLED=false (rare; no-data alarms are cheap).
    // ALARM_EMAIL subscribes the topic to that address; without it,
    // the topic exists but has no subscribers (set later via aws sns
    // subscribe).
    if (siteWebAcl && (process.env.WAF_ALARMS_ENABLED ?? 'true').toLowerCase() !== 'false') {
      new WafAlarms(this, 'EdgeAclAlarms', {
        stage: config.stage,
        metricNames: siteWebAcl.metricNames,
        alarmEmail: process.env.ALARM_EMAIL,
        scrapeThresholdPerMin: process.env.WAF_SCRAPE_THRESHOLD ? Number(process.env.WAF_SCRAPE_THRESHOLD) : undefined,
        credentialStuffingThresholdPerMin: process.env.WAF_CRED_STUFFING_THRESHOLD ? Number(process.env.WAF_CRED_STUFFING_THRESHOLD) : undefined,
      });
    }

    // Access gate (edge/staging-gate.ts). On by default for staging only;
    // STAGE_GATE_ENABLED overrides in both directions. When on, its
    // site function also does the SPA rewrite (one viewer-request
    // function per behavior).
    // Strict on purpose: a stray `0`/`off` must not silently put an
    // empty, fail-closed gate in front of prod.
    const gateFlag = (process.env.STAGE_GATE_ENABLED ?? '').toLowerCase();
    if (gateFlag && gateFlag !== 'true' && gateFlag !== 'false') {
      throw new Error(`STAGE_GATE_ENABLED must be 'true' or 'false', got '${process.env.STAGE_GATE_ENABLED}'`);
    }
    const gateEnabled = gateFlag ? gateFlag === 'true' : config.stage === 'staging';
    const gate = gateEnabled ? new StagingGate(this, 'StagingGate') : undefined;

    // SPA routing for the S3 behavior only. See edge/spa-rewrite.ts for
    // why this is not a distribution-level errorResponses rule.
    const siteRequestFunction = gate
      ? gate.siteFunction
      : new cloudfront.Function(this, 'SpaRewrite', {
          code: cloudfront.FunctionCode.fromInline(SPA_REWRITE_FUNCTION_CODE),
          runtime: cloudfront.FunctionRuntime.JS_2_0,
          comment: 'Rewrite client-side routes to /index.html (S3 behavior only)',
        });
    const apiFunctionAssociations = gate
      ? { functionAssociations: [{ function: gate.apiFunction, eventType: cloudfront.FunctionEventType.VIEWER_REQUEST }] }
      : {};

    // CloudFront distribution
    this.distribution = new cloudfront.Distribution(this, 'Distribution', {
      ...(siteWebAcl ? { webAclId: siteWebAcl.arn } : {}),
      defaultBehavior: {
        origin: s3Origin,
        viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
        cachePolicy: cloudfront.CachePolicy.CACHING_OPTIMIZED,
        functionAssociations: [
          { function: siteRequestFunction, eventType: cloudfront.FunctionEventType.VIEWER_REQUEST },
        ],
        ...(responseHeadersPolicy ? { responseHeadersPolicy } : {}),
      },
      additionalBehaviors: {
        '/api/*': {
          origin: apiOrigin,
          viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
          allowedMethods: cloudfront.AllowedMethods.ALLOW_ALL,
          cachePolicy: cloudfront.CachePolicy.CACHING_DISABLED,
          originRequestPolicy: cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
          ...apiFunctionAssociations,
          ...(responseHeadersPolicy ? { responseHeadersPolicy } : {}),
        },
        '/health': {
          origin: apiOrigin,
          viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
          allowedMethods: cloudfront.AllowedMethods.ALLOW_GET_HEAD,
          cachePolicy: cloudfront.CachePolicy.CACHING_DISABLED,
          originRequestPolicy: cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER,
          ...apiFunctionAssociations,
          ...(responseHeadersPolicy ? { responseHeadersPolicy } : {}),
        },
      },
      defaultRootObject: 'index.html',
      // Custom domain + TLS
      ...(config.domain ? {
        domainNames: [config.domain.domainName],
        certificate,
      } : {}),
      // No errorResponses: they apply to every behavior and would turn
      // API 403/404 JSON into a 200 index.html. SPA routing is the
      // spaRewrite function on the default behavior instead.
    });

    // Route53 A record: <domain> → CloudFront (www.specodex.com on prod,
    // staging.specodex.advin.io on staging).
    if (config.domain && hostedZone) {
      new route53.ARecord(this, 'SiteAliasRecord', {
        zone: hostedZone,
        recordName: config.domain.domainName,
        target: route53.RecordTarget.fromAlias(
          new targets.CloudFrontTarget(this.distribution),
        ),
      });
    }

    // Deploy all frontend files to S3 with short default cache.
    // Vite-hashed assets (JS/CSS) are cache-busted by filename so the
    // short TTL only matters for index.html — the file that must update
    // immediately on deploy.  This avoids the split-deployment pitfall
    // where exclude patterns can silently drop index.html.
    new s3deploy.BucketDeployment(this, 'DeployFrontend', {
      sources: [s3deploy.Source.asset(path.join(__dirname, '../../frontend/dist'))],
      destinationBucket: bucket,
      distribution: this.distribution,
      distributionPaths: ['/*'],
      cacheControl: [s3deploy.CacheControl.maxAge(cdk.Duration.seconds(60)), s3deploy.CacheControl.mustRevalidate()],
    });

    // Outputs
    new cdk.CfnOutput(this, 'CloudFrontUrl', {
      value: `https://${this.distribution.distributionDomainName}`,
      description: `CloudFront distribution URL (${config.stage})`,
      exportName: `Specodex-${config.stage}-FrontendUrl`,
    });

    if (config.domain) {
      new cdk.CfnOutput(this, 'SiteUrl', {
        value: `https://${config.domain.domainName}`,
        description: `Custom domain URL (${config.stage})`,
        exportName: `Specodex-${config.stage}-SiteUrl`,
      });
    }

    new cdk.CfnOutput(this, 'DistributionId', {
      value: this.distribution.distributionId,
      description: `CloudFront distribution ID (${config.stage})`,
      exportName: `Specodex-${config.stage}-DistributionId`,
    });

    new cdk.CfnOutput(this, 'BucketName', {
      value: bucket.bucketName,
      description: `Frontend S3 bucket name (${config.stage})`,
      exportName: `Specodex-${config.stage}-FrontendBucket`,
    });
  }
}
