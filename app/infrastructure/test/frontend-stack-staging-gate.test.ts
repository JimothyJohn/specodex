/**
 * Staging gate + domain wiring in FrontendStack (synth assertions).
 */

import * as fs from 'fs';
import * as path from 'path';
import * as cdk from 'aws-cdk-lib';
import * as apigwv2 from 'aws-cdk-lib/aws-apigatewayv2';
import { Template } from 'aws-cdk-lib/assertions';
import { FrontendStack } from '../lib/frontend-stack';
import { AppConfig, getConfig } from '../lib/config';

const distDir = path.join(__dirname, '../../frontend/dist');
let createdDist = false;

beforeAll(() => {
  if (!fs.existsSync(distDir)) {
    fs.mkdirSync(distDir, { recursive: true });
    fs.writeFileSync(path.join(distDir, 'index.html'), '<!-- test placeholder -->');
    createdDist = true;
  }
});

afterAll(() => {
  if (createdDist) fs.rmSync(distDir, { recursive: true, force: true });
});

const ENV_KEYS = [
  'STAGE_GATE_ENABLED',
  'WAF_ENABLED',
  'DOMAIN_NAME',
  'CERTIFICATE_ARN',
  'HOSTED_ZONE_NAME',
  'STAGE',
  'AWS_ACCOUNT_ID',
  'CDK_DEFAULT_ACCOUNT',
] as const;
const saved: Record<string, string | undefined> = {};

beforeEach(() => {
  for (const k of ENV_KEYS) {
    saved[k] = process.env[k];
    delete process.env[k];
  }
});
afterEach(() => {
  for (const k of ENV_KEYS) {
    if (saved[k] === undefined) delete process.env[k];
    else process.env[k] = saved[k];
  }
});

const ACCOUNT = '111111111111';
const ZONE = 'example.com';
const ZONE_ID = 'Z0TESTZONE123';

function synth(stage: string, domain?: AppConfig['domain']): Template {
  const app = new cdk.App({
    context: {
      [`hosted-zone:account=${ACCOUNT}:domainName=${ZONE}:region=us-east-1`]: {
        Id: `/hostedzone/${ZONE_ID}`,
        Name: `${ZONE}.`,
      },
    },
  });
  const env = { account: ACCOUNT, region: 'us-east-1' };
  const apiStack = new cdk.Stack(app, 'TestApiHost', { env });
  const api = new apigwv2.HttpApi(apiStack, 'TestApi');
  const config: AppConfig = {
    stage,
    env,
    tableName: `products-${stage}`,
    ssmPrefix: `/datasheetminer/${stage}`,
    domain,
  };
  const stack = new FrontendStack(app, 'TestFrontend', config, { env, api });
  return Template.fromStack(stack);
}

function distConfig(t: Template): Record<string, any> {
  const d = Object.values(t.findResources('AWS::CloudFront::Distribution'))[0] as any;
  return d.Properties.DistributionConfig;
}

const patterns = (cfg: Record<string, any>) =>
  Object.fromEntries(
    (cfg.CacheBehaviors as any[]).map(b => [b.PathPattern, b.FunctionAssociations]),
  );

function functionsByComment(t: Template): string[] {
  return Object.values(t.findResources('AWS::CloudFront::Function')).map(
    (f: any) => f.Properties.FunctionConfig.Comment as string,
  );
}

describe('gate default by stage', () => {
  it('is on for staging: KVS, site function on default, api function on /api/* and /health', () => {
    const t = synth('staging');
    t.resourceCountIs('AWS::CloudFront::KeyValueStore', 1);
    t.resourceCountIs('AWS::CloudFront::Function', 2);
    const cfg = distConfig(t);
    expect(cfg.DefaultCacheBehavior.FunctionAssociations).toHaveLength(1);
    expect(cfg.DefaultCacheBehavior.FunctionAssociations[0].EventType).toBe('viewer-request');
    const p = patterns(cfg);
    expect(p['/api/*']).toHaveLength(1);
    expect(p['/api/*'][0].EventType).toBe('viewer-request');
    expect(p['/health']).toHaveLength(1);
    expect(p['/health'][0].EventType).toBe('viewer-request');
    expect(t.toJSON().Outputs.GateStoreArn).toBeDefined();
    // the gate replaces the standalone SPA function
    const fns = functionsByComment(t).join('|');
    expect(fns.toLowerCase()).toContain('gate');
  });

  it('gate functions on the default behavior and api behaviors are different, with the KVS attached', () => {
    const t = synth('staging');
    const cfg = distConfig(t);
    const site = JSON.stringify(cfg.DefaultCacheBehavior.FunctionAssociations);
    const api = JSON.stringify(patterns(cfg)['/api/*']);
    expect(site).not.toEqual(api);
    for (const f of Object.values(t.findResources('AWS::CloudFront::Function')) as any[]) {
      expect(f.Properties.FunctionConfig.KeyValueStoreAssociations).toHaveLength(1);
      expect(f.Properties.FunctionConfig.Runtime).toBe('cloudfront-js-2.0');
    }
  });

  it.each(['prod', 'dev'])('is off for %s: old shape, no KVS, no output', stage => {
    const t = synth(stage);
    t.resourceCountIs('AWS::CloudFront::KeyValueStore', 0);
    t.resourceCountIs('AWS::CloudFront::Function', 1);
    const cfg = distConfig(t);
    expect(cfg.DefaultCacheBehavior.FunctionAssociations).toHaveLength(1);
    for (const b of cfg.CacheBehaviors) expect(b.FunctionAssociations).toBeUndefined();
    expect(t.toJSON().Outputs?.GateStoreArn).toBeUndefined();
  });
});

describe('STAGE_GATE_ENABLED override', () => {
  it('false turns the gate off on staging', () => {
    process.env.STAGE_GATE_ENABLED = 'false';
    const t = synth('staging');
    t.resourceCountIs('AWS::CloudFront::KeyValueStore', 0);
    t.resourceCountIs('AWS::CloudFront::Function', 1);
    for (const b of distConfig(t).CacheBehaviors) expect(b.FunctionAssociations).toBeUndefined();
  });

  it('true turns the gate on for prod and dev', () => {
    process.env.STAGE_GATE_ENABLED = 'true';
    for (const stage of ['prod', 'dev']) {
      const t = synth(stage);
      t.resourceCountIs('AWS::CloudFront::KeyValueStore', 1);
      t.resourceCountIs('AWS::CloudFront::Function', 2);
      expect(patterns(distConfig(t))['/health']).toHaveLength(1);
    }
  });
});

describe('certificate and alias', () => {
  const domain = { domainName: `staging.${ZONE}`, hostedZoneName: ZONE };

  it('creates a DNS-validated certificate when no CERTIFICATE_ARN, and uses it', () => {
    const t = synth('staging', domain);
    t.resourceCountIs('AWS::CertificateManager::Certificate', 1);
    t.hasResourceProperties('AWS::CertificateManager::Certificate', {
      DomainName: `staging.${ZONE}`,
      ValidationMethod: 'DNS',
      DomainValidationOptions: [
        { DomainName: `staging.${ZONE}`, HostedZoneId: ZONE_ID },
      ],
    });
    const cfg = distConfig(t);
    expect(cfg.Aliases).toEqual([`staging.${ZONE}`]);
    expect(cfg.ViewerCertificate.AcmCertificateArn).toBeDefined();
    expect(cfg.ViewerCertificate.AcmCertificateArn.Ref).toMatch(/Certificate/);
    t.hasResourceProperties('AWS::Route53::RecordSet', {
      Name: `staging.${ZONE}.`,
      Type: 'A',
      HostedZoneId: ZONE_ID,
    });
  });

  it('uses a pinned CERTIFICATE_ARN and creates no certificate (prod)', () => {
    const arn = `arn:aws:acm:us-east-1:${ACCOUNT}:certificate/abc-123`;
    const t = synth('prod', { ...domain, certificateArn: arn });
    t.resourceCountIs('AWS::CertificateManager::Certificate', 0);
    expect(distConfig(t).ViewerCertificate.AcmCertificateArn).toBe(arn);
    t.hasResourceProperties('AWS::Route53::RecordSet', { Type: 'A' });
  });

  it('has no alias, certificate or record without a domain', () => {
    const t = synth('staging');
    t.resourceCountIs('AWS::CertificateManager::Certificate', 0);
    t.resourceCountIs('AWS::Route53::RecordSet', 0);
    expect(distConfig(t).Aliases).toBeUndefined();
  });
});

describe('getConfig domain parsing', () => {
  beforeEach(() => {
    process.env.STAGE = 'staging';
    process.env.AWS_ACCOUNT_ID = ACCOUNT;
  });

  it('DOMAIN_NAME alone yields a domain with no certificateArn', () => {
    process.env.DOMAIN_NAME = 'staging.example.com';
    process.env.HOSTED_ZONE_NAME = 'example.com';
    const c = getConfig();
    expect(c.domain?.domainName).toBe('staging.example.com');
    expect(c.domain?.hostedZoneName).toBe('example.com');
    expect(c.domain?.certificateArn).toBeUndefined();
  });

  it('an empty CERTIFICATE_ARN counts as unset', () => {
    process.env.DOMAIN_NAME = 'staging.example.com';
    process.env.HOSTED_ZONE_NAME = 'example.com';
    process.env.CERTIFICATE_ARN = '';
    expect(getConfig().domain?.certificateArn).toBeUndefined();
  });

  it('CERTIFICATE_ARN is carried through', () => {
    process.env.DOMAIN_NAME = 'x.example.com';
    process.env.HOSTED_ZONE_NAME = 'example.com';
    process.env.CERTIFICATE_ARN = 'arn:aws:acm:us-east-1:1:certificate/z';
    expect(getConfig().domain?.certificateArn).toBe('arn:aws:acm:us-east-1:1:certificate/z');
  });

  it('no DOMAIN_NAME yields no domain', () => {
    expect(getConfig().domain).toBeUndefined();
  });
});

describe('STAGE_GATE_ENABLED validation', () => {
  it.each(['0', 'no', 'off', 'yes', '1', 'enabled', 'tru'])(
    'rejects %j with an error naming the variable',
    value => {
      process.env.STAGE_GATE_ENABLED = value;
      for (const stage of ['staging', 'prod']) {
        expect(() => synth(stage)).toThrow(/STAGE_GATE_ENABLED/);
      }
    },
  );

  it.each(['true', 'TRUE', 'True'])('accepts %j as on', value => {
    process.env.STAGE_GATE_ENABLED = value;
    synth('prod').resourceCountIs('AWS::CloudFront::KeyValueStore', 1);
  });

  it.each(['false', 'FALSE', 'False'])('accepts %j as off', value => {
    process.env.STAGE_GATE_ENABLED = value;
    synth('staging').resourceCountIs('AWS::CloudFront::KeyValueStore', 0);
  });

  it('unset keeps the stage default', () => {
    synth('staging').resourceCountIs('AWS::CloudFront::KeyValueStore', 1);
    synth('prod').resourceCountIs('AWS::CloudFront::KeyValueStore', 0);
  });
});
