/**
 * Access gate for non-prod distributions (staging.specodex.advin.io).
 *
 * A CloudFront Function (viewer-request) on every behavior, reading its
 * credentials from a CloudFront KeyValueStore. The secret never appears
 * in git, in the synthesized template, or in the function code: the
 * store is created empty and seeded out of band (two keys, below). An
 * unseeded store fails CLOSED — every request gets 401.
 *
 * Two ways in:
 *   - `Authorization: Basic <KVS basic_credentials>` — the browser
 *     prompt. On GET/HEAD the function answers 302 back to the same URL
 *     with a `specodex_gate` cookie, because the app's own logged-in API
 *     calls send `Authorization: Bearer …`, which replaces the browser's
 *     Basic credentials — the cookie is what keeps those calls through.
 *     Other methods with valid Basic pass straight through.
 *   - Cookie `specodex_gate=<KVS cookie_token>` — browsers after the
 *     redirect, and the CI smoke tests (STAGING_GATE_TOKEN secret).
 * The gate's own Basic header and cookie are stripped before the
 * request reaches S3 or the API, so the Express auth middleware never
 * sees a Basic credential it would reject.
 *
 * KVS keys:
 *   basic_credentials  base64("<user>:<password>")
 *   cookie_token       random string, ≥ 32 chars
 *
 * Seed / rotate:  scripts/staging_gate_seed.py  (stores the plaintext
 * login in SSM /datasheetminer/staging/gate-login).
 *
 * Source is a string because CloudFront Functions run their own JS
 * runtime (cloudfront-js-2.0), not Node.
 */

import * as cdk from 'aws-cdk-lib';
import * as cloudfront from 'aws-cdk-lib/aws-cloudfront';
import { Construct } from 'constructs';

export const GATE_COOKIE_NAME = 'specodex_gate';
export const GATE_KVS_BASIC_KEY = 'basic_credentials';
export const GATE_KVS_TOKEN_KEY = 'cookie_token';
/** 30 days. */
export const GATE_COOKIE_MAX_AGE = 2592000;

/**
 * Build the function source. `spaRewrite` folds in the same route rule
 * as edge/spa-rewrite.ts (keep the two in step), because a behavior
 * takes only one viewer-request function.
 */
export function buildGateFunctionCode(opts: { spaRewrite: boolean }): string {
  const spa = opts.spaRewrite
    ? `
  var last = request.uri.substring(request.uri.lastIndexOf('/') + 1);
  if (last.indexOf('.') === -1) {
    request.uri = '/index.html';
  }`
    : '';
  return `
import cf from 'cloudfront';
const kvs = cf.kvs();

function deny() {
  return {
    statusCode: 401,
    statusDescription: 'Unauthorized',
    headers: {
      'www-authenticate': { value: 'Basic realm="Specodex staging", charset="UTF-8"' },
      'cache-control': { value: 'no-store' },
    },
  };
}

// Percent-encode everything outside printable ASCII (0x21-0x7e) so the
// Location header can't carry CR/LF, spaces or raw UTF-8. Already-safe
// characters, including existing %XX escapes, pass through unchanged.
function safe(s) {
  var out = '';
  for (var i = 0; i < s.length; i++) {
    var c = s.charCodeAt(i);
    if (c >= 0x21 && c <= 0x7e) {
      out += s.charAt(i);
      continue;
    }
    if (c >= 0xd800 && c <= 0xdbff && i + 1 < s.length) {
      var d = s.charCodeAt(i + 1);
      if (d >= 0xdc00 && d <= 0xdfff) {
        out += encodeURIComponent(s.charAt(i) + s.charAt(i + 1));
        i++;
        continue;
      }
    }
    if (c >= 0xd800 && c <= 0xdfff) {
      out += '%EF%BF%BD';
      continue;
    }
    out += encodeURIComponent(s.charAt(i));
  }
  return out;
}

// Same-origin path: collapse any leading run of '/' and '\\' (char 92)
// to one '/', so '//evil.example' can't become a protocol-relative
// redirect off-site.
function samePath(uri) {
  var k = 0;
  while (k < uri.length && (uri.charAt(k) === '/' || uri.charCodeAt(k) === 92)) k++;
  return '/' + safe(uri.substring(k));
}

function queryString(q) {
  var parts = [];
  for (var k in q) {
    var v = q[k];
    if (v.multiValue) {
      for (var i = 0; i < v.multiValue.length; i++) parts.push(safe(k) + '=' + safe(v.multiValue[i].value));
    } else {
      parts.push(safe(k) + '=' + safe(v.value));
    }
  }
  return parts.length ? '?' + parts.join('&') : '';
}

async function handler(event) {
  var request = event.request;
  var token;
  var basic;
  try {
    token = await kvs.get('${GATE_KVS_TOKEN_KEY}');
    basic = await kvs.get('${GATE_KVS_BASIC_KEY}');
  } catch (e) {
    return deny();
  }
  if (!token || token.length < 32 || !basic) {
    return deny();
  }

  var authorized = false;
  var cookie = request.cookies['${GATE_COOKIE_NAME}'];
  if (cookie && cookie.value === token) {
    authorized = true;
    delete request.cookies['${GATE_COOKIE_NAME}'];
  }

  var auth = request.headers['authorization'];
  if (auth && auth.value === 'Basic ' + basic) {
    delete request.headers['authorization'];
    if (!authorized && (request.method === 'GET' || request.method === 'HEAD')) {
      return {
        statusCode: 302,
        statusDescription: 'Found',
        headers: {
          location: { value: samePath(request.uri) + queryString(request.querystring) },
          'cache-control': { value: 'no-store' },
        },
        cookies: {
          '${GATE_COOKIE_NAME}': {
            value: token,
            attributes: 'Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=${GATE_COOKIE_MAX_AGE}',
          },
        },
      };
    }
    authorized = true;
  }

  if (!authorized) {
    return deny();
  }
${spa}
  return request;
}
`;
}

/** KVS + the two gate functions (S3 behavior with SPA rewrite, API behaviors without). */
export class StagingGate extends Construct {
  public readonly store: cloudfront.KeyValueStore;
  public readonly siteFunction: cloudfront.Function;
  public readonly apiFunction: cloudfront.Function;

  constructor(scope: Construct, id: string) {
    super(scope, id);

    this.store = new cloudfront.KeyValueStore(this, 'Store', {
      comment: 'Staging access gate credentials (seeded out of band)',
    });

    this.siteFunction = new cloudfront.Function(this, 'SiteFunction', {
      code: cloudfront.FunctionCode.fromInline(buildGateFunctionCode({ spaRewrite: true })),
      runtime: cloudfront.FunctionRuntime.JS_2_0,
      keyValueStore: this.store,
      comment: 'Staging gate + SPA rewrite (S3 behavior)',
    });

    this.apiFunction = new cloudfront.Function(this, 'ApiFunction', {
      code: cloudfront.FunctionCode.fromInline(buildGateFunctionCode({ spaRewrite: false })),
      runtime: cloudfront.FunctionRuntime.JS_2_0,
      keyValueStore: this.store,
      comment: 'Staging gate (API + health behaviors)',
    });

    new cdk.CfnOutput(cdk.Stack.of(this), 'GateStoreArn', {
      value: this.store.keyValueStoreArn,
      description: 'KeyValueStore holding the staging gate credentials',
    });
  }
}
