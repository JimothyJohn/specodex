/**
 * Staging gate CloudFront Function semantics, evaluated in jest with an
 * injected fake `cloudfront` module (kvs().get resolves/rejects per case).
 */

import { buildGateFunctionCode } from '../lib/edge/staging-gate';

const TOKEN = 'a'.repeat(40);
const CREDS = Buffer.from('nick:s3cret').toString('base64');
const GOOD_BASIC = `Basic ${CREDS}`;

type Kvs = Record<string, string> | 'throw';

/* eslint-disable @typescript-eslint/no-explicit-any */
function makeHandler(spaRewrite: boolean, store: Kvs): (e: any) => Promise<any> {
  const code = buildGateFunctionCode({ spaRewrite }).replace(
    /import cf from 'cloudfront';/,
    '',
  );
  const cf = {
    kvs: () => ({
      get: async (k: string) => {
        if (store === 'throw') throw new Error('KeyNotFound');
        if (!(k in store)) throw new Error('KeyNotFound');
        return store[k];
      },
    }),
  };
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  return new Function('cf', `${code}; return handler;`)(cf);
}

const SEEDED: Kvs = { cookie_token: TOKEN, basic_credentials: CREDS };

function ev(over: {
  method?: string;
  uri?: string;
  querystring?: Record<string, any>;
  headers?: Record<string, { value: string }>;
  cookies?: Record<string, { value: string }>;
}) {
  return {
    request: {
      method: 'GET',
      uri: '/',
      querystring: {},
      headers: {},
      cookies: {},
      ...over,
    },
  };
}

const run = (store: Kvs, e: any, spa = false) => makeHandler(spa, store)(e);

describe('gate: denial', () => {
  it('401s with a Basic challenge when the store is unseeded (kvs throws)', async () => {
    const r = await run('throw', ev({ headers: { authorization: { value: GOOD_BASIC } } }));
    expect(r.statusCode).toBe(401);
    expect(r.headers['www-authenticate'].value).toMatch(/^Basic /);
  });

  it('401s when only one key is seeded', async () => {
    const r = await run(
      { cookie_token: TOKEN },
      ev({ cookies: { specodex_gate: { value: TOKEN } } }),
    );
    expect(r.statusCode).toBe(401);
  });

  it('401s when the token is shorter than 32 chars, even with a matching cookie', async () => {
    const short = 'b'.repeat(31);
    const r = await run(
      { cookie_token: short, basic_credentials: CREDS },
      ev({ cookies: { specodex_gate: { value: short } } }),
    );
    expect(r.statusCode).toBe(401);
  });

  it('401s on an empty token', async () => {
    const r = await run(
      { cookie_token: '', basic_credentials: CREDS },
      ev({ cookies: { specodex_gate: { value: '' } } }),
    );
    expect(r.statusCode).toBe(401);
  });

  it('401s on empty basic credentials, even with the right cookie', async () => {
    const r = await run(
      { cookie_token: TOKEN, basic_credentials: '' },
      ev({ cookies: { specodex_gate: { value: TOKEN } } }),
    );
    expect(r.statusCode).toBe(401);
  });

  it('401s with no credentials', async () => {
    const r = await run(SEEDED, ev({}));
    expect(r.statusCode).toBe(401);
    expect(r.headers['www-authenticate'].value).toMatch(/^Basic /);
  });

  it('401s on a wrong cookie', async () => {
    const r = await run(SEEDED, ev({ cookies: { specodex_gate: { value: 'c'.repeat(40) } } }));
    expect(r.statusCode).toBe(401);
  });

  it('401s on an almost-right cookie (token prefix / suffix)', async () => {
    for (const v of [TOKEN.slice(0, -1), TOKEN + 'x']) {
      const r = await run(SEEDED, ev({ cookies: { specodex_gate: { value: v } } }));
      expect(r.statusCode).toBe(401);
    }
  });

  it('401s on wrong Basic credentials', async () => {
    const bad = `Basic ${Buffer.from('nick:wrong').toString('base64')}`;
    const r = await run(SEEDED, ev({ headers: { authorization: { value: bad } } }));
    expect(r.statusCode).toBe(401);
  });

  it('401s on the correct credentials under a different scheme or case', async () => {
    for (const v of [`Bearer ${CREDS}`, `basic ${CREDS}`, CREDS]) {
      const r = await run(SEEDED, ev({ headers: { authorization: { value: v } } }));
      expect(r.statusCode).toBe(401);
    }
  });

  it('401s on Bearer alone (no cookie)', async () => {
    const r = await run(SEEDED, ev({ headers: { authorization: { value: 'Bearer abc.def' } } }));
    expect(r.statusCode).toBe(401);
  });

  it('401s on a right-named cookie whose value is the Basic credentials', async () => {
    const r = await run(SEEDED, ev({ cookies: { specodex_gate: { value: CREDS } } }));
    expect(r.statusCode).toBe(401);
  });
});

describe('gate: Basic -> cookie redirect', () => {
  it.each(['GET', 'HEAD'])('%s with correct Basic redirects and sets the cookie', async method => {
    const r = await run(
      SEEDED,
      ev({ method, uri: '/products', headers: { authorization: { value: GOOD_BASIC } } }),
    );
    expect(r.statusCode).toBe(302);
    expect(r.headers.location.value).toBe('/products');
    const c = r.cookies.specodex_gate;
    expect(c.value).toBe(TOKEN);
    for (const a of ['Path=/', 'Secure', 'HttpOnly', 'SameSite=Lax', 'Max-Age=2592000']) {
      expect(c.attributes).toContain(a);
    }
    // never leaks the Basic credentials back
    expect(JSON.stringify(r)).not.toContain(CREDS);
  });

  it('preserves the query string in the redirect, expanding multiValue', async () => {
    const r = await run(
      SEEDED,
      ev({
        uri: '/api/products',
        querystring: {
          type: { value: 'motor' },
          tag: { value: 'a', multiValue: [{ value: 'a' }, { value: 'b' }] },
        },
        headers: { authorization: { value: GOOD_BASIC } },
      }),
    );
    expect(r.statusCode).toBe(302);
    expect(r.headers.location.value).toBe('/api/products?type=motor&tag=a&tag=b');
  });

  it('redirects to the original uri, not /index.html, when spaRewrite is on', async () => {
    const r = await run(
      SEEDED,
      ev({ uri: '/build', headers: { authorization: { value: GOOD_BASIC } } }),
      true,
    );
    expect(r.statusCode).toBe(302);
    expect(r.headers.location.value).toBe('/build');
  });

  it.each(['POST', 'PUT', 'DELETE', 'PATCH'])(
    '%s with correct Basic passes through, Authorization stripped, no redirect',
    async method => {
      const e = ev({
        method,
        uri: '/api/x',
        headers: { authorization: { value: GOOD_BASIC }, 'x-keep': { value: '1' } },
      });
      const r = await run(SEEDED, e);
      expect(r.statusCode).toBeUndefined();
      expect(r.headers.authorization).toBeUndefined();
      expect(r.headers['x-keep']).toEqual({ value: '1' });
      expect(r.uri).toBe('/api/x');
    },
  );
});

describe('gate: cookie passes', () => {
  it('passes with the right cookie and strips only the gate cookie', async () => {
    const r = await run(
      SEEDED,
      ev({
        uri: '/api/products',
        cookies: { specodex_gate: { value: TOKEN }, session: { value: 'keep' } },
      }),
    );
    expect(r.statusCode).toBeUndefined();
    expect(r.uri).toBe('/api/products');
    expect(r.cookies.specodex_gate).toBeUndefined();
    expect(r.cookies.session).toEqual({ value: 'keep' });
  });

  it('leaves an Authorization: Bearer header intact', async () => {
    const r = await run(
      SEEDED,
      ev({
        cookies: { specodex_gate: { value: TOKEN } },
        headers: { authorization: { value: 'Bearer jwt.tok.en' } },
      }),
    );
    expect(r.statusCode).toBeUndefined();
    expect(r.headers.authorization).toEqual({ value: 'Bearer jwt.tok.en' });
  });

  it('removes a gate Basic header that arrives alongside a valid cookie, and does not redirect', async () => {
    const r = await run(
      SEEDED,
      ev({
        cookies: { specodex_gate: { value: TOKEN } },
        headers: { authorization: { value: GOOD_BASIC } },
      }),
    );
    expect(r.statusCode).toBeUndefined();
    expect(r.headers.authorization).toBeUndefined();
  });

  it('keeps a non-gate Basic header alongside a valid cookie', async () => {
    const other = `Basic ${Buffer.from('other:pw').toString('base64')}`;
    const r = await run(
      SEEDED,
      ev({
        cookies: { specodex_gate: { value: TOKEN } },
        headers: { authorization: { value: other } },
      }),
    );
    expect(r.statusCode).toBeUndefined();
    expect(r.headers.authorization).toEqual({ value: other });
  });
});

describe('gate: SPA rewrite', () => {
  const authed = (uri: string) => ev({ uri, cookies: { specodex_gate: { value: TOKEN } } });

  it.each(['/', '/build', '/projects/0a69acc3-1275', '/welcome/'])(
    'spaRewrite:true routes %s to /index.html',
    async uri => {
      expect((await run(SEEDED, authed(uri), true)).uri).toBe('/index.html');
    },
  );

  it.each(['/assets/index-B1frycvV.js', '/robots.txt', '/manifest.json'])(
    'spaRewrite:true leaves %s alone',
    async uri => {
      expect((await run(SEEDED, authed(uri), true)).uri).toBe(uri);
    },
  );

  it.each(['/', '/build', '/api/products', '/health'])(
    'spaRewrite:false never rewrites %s',
    async uri => {
      expect((await run(SEEDED, authed(uri), false)).uri).toBe(uri);
    },
  );

  it('spaRewrite does not bypass the gate', async () => {
    expect((await run(SEEDED, ev({ uri: '/build' }), true)).statusCode).toBe(401);
  });
});

describe('gate: 302 location is a safe same-origin path', () => {
  const basicGet = (uri: string, querystring: Record<string, any> = {}) =>
    ev({ uri, querystring, headers: { authorization: { value: GOOD_BASIC } } });
  const loc = async (uri: string, q: Record<string, any> = {}) => {
    const r = await run(SEEDED, basicGet(uri, q));
    expect(r.statusCode).toBe(302);
    return r.headers.location.value as string;
  };

  it.each([
    ['//evil.example/x', '/evil.example/x'],
    ['///evil.example', '/evil.example'],
    ['/\\evil.example', '/evil.example'],
    ['\\\\evil.example/x', '/evil.example/x'],
    ['/\\/\\evil.example', '/evil.example'],
    ['/products', '/products'],
    ['/', '/'],
  ])('uri %j redirects to %j (no open redirect)', async (uri, expected) => {
    expect(await loc(uri)).toBe(expected);
  });

  it('never yields a protocol-relative location for any slash/backslash run', async () => {
    for (const lead of ['//', '///', '/\\', '\\/', '\\\\', '////\\//']) {
      const l = await loc(`${lead}evil.example/p`, { a: { value: '1' } });
      expect(l).toMatch(/^\/[^/\\]/);
    }
  });

  it('percent-encodes control characters, spaces and non-ASCII in the uri', async () => {
    expect(await loc('/a b')).toBe('/a%20b');
    expect(await loc('/a\r\nSet-Cookie: x=1')).toBe('/a%0D%0ASet-Cookie:%20x=1');
    expect(await loc('/a\tb\x00c\x7fd')).toBe('/a%09b%00c%7Fd');
    expect(await loc('/café')).toBe('/caf%C3%A9');
  });

  it('percent-encodes unsafe characters in query values', async () => {
    const l = await loc('/p', {
      q: { value: 'a b\r\nX: y' },
      u: { value: 'naïve' },
    });
    expect(l).toBe('/p?q=a%20b%0D%0AX:%20y&u=na%C3%AFve');
  });

  it('encodes unsafe characters inside multiValue entries too', async () => {
    const l = await loc('/p', {
      t: { value: 'a', multiValue: [{ value: 'a b' }, { value: 'c\n' }] },
    });
    expect(l).toBe('/p?t=a%20b&t=c%0A');
  });

  it('leaves safe characters and existing %XX sequences untouched', async () => {
    expect(await loc('/a%20b/%C3%A9/x-y_z.~', { k: { value: 'v%41%2f' } })).toBe(
      '/a%20b/%C3%A9/x-y_z.~?k=v%41%2f',
    );
  });

  it('emits only printable ASCII in location for arbitrary code points', async () => {
    for (let c = 0; c < 0x250; c++) {
      const l = await loc(`/x${String.fromCharCode(c)}y`, {
        k: { value: `v${String.fromCharCode(c)}` },
      });
      // eslint-disable-next-line no-control-regex
      expect(l).toMatch(/^[\x21-\x7e]+$/);
    }
  });
});
