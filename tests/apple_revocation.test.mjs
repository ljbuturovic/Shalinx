import assert from 'node:assert/strict';
import test from 'node:test';
import { APPLE_NATIVE_ID, APPLE_WEB_ID, normalizeApplePrivateKey, revokeAppleCredential } from
  '../supabase/functions/delete-account/apple.js';

const user = { identities: [{ provider: 'apple', provider_id: 'linked-subject' }] };

function setup(audience = APPLE_NATIVE_ID, options = {}) {
  const calls = [];
  const deps = {
    diagnostic: (...args) => { calls.push(['diagnostic', ...args]); },
    verifyIdentityToken: async (token, expected) => {
      calls.push(['verify', token, expected]);
      return { sub: token === 'exchanged-id' ?
        (options.exchangedSubject ?? 'linked-subject') : (options.subject ?? 'linked-subject'),
      aud: audience };
    },
    clientSecret: async clientId => { calls.push(['secret', clientId]); return 'server-secret'; },
    send: async (url, init) => {
      const body = Object.fromEntries(init.body.entries());
      calls.push(['send', url, body]);
      if (url.endsWith('/auth/token')) return new Response(JSON.stringify(
        options.exchangeStatus && options.exchangeStatus !== 200
          ? { error: 'invalid_client', error_description: 'never log token or secret' }
          : { id_token: 'exchanged-id', refresh_token: 'refresh', access_token: 'access' }),
      { status: options.exchangeStatus ?? 200 });
      return new Response(options.revokeStatus && options.revokeStatus !== 200
        ? JSON.stringify({ error: 'invalid_grant', error_description: 'never log token or secret' }) : null,
      { status: options.revokeStatus ?? 200 });
    },
  };
  return { calls, deps };
}

test('native and web authorization codes use separate client ID audiences', async () => {
  for (const audience of [APPLE_NATIVE_ID, APPLE_WEB_ID]) {
    const { calls, deps } = setup(audience);
    assert.equal(await revokeAppleCredential(user, 'one-time-code', 'fresh-id', deps), true);
    const sends = calls.filter(call => call[0] === 'send');
    assert.equal(sends.length, 2);
    assert.equal(sends[0][2].client_id, audience);
    assert.equal(sends[0][2].code, 'one-time-code');
    assert.equal(sends[1][2].client_id, audience);
    assert.equal(sends[1][2].token, 'refresh');
    assert.equal(sends[1][2].token_type_hint, 'refresh_token');
    assert.deepEqual(calls.filter(call => call[0] === 'verify')[1][2], audience);
  }
});

test('mismatched Apple subject cannot exchange or revoke another account', async () => {
  const { calls, deps } = setup(APPLE_NATIVE_ID, { subject: 'stranger' });
  assert.equal(await revokeAppleCredential(user, 'code', 'id-token', deps), false);
  assert.equal(calls.filter(call => call[0] === 'send').length, 0);
  const exchanged = setup(APPLE_NATIVE_ID, { exchangedSubject: 'stranger' });
  assert.equal(await revokeAppleCredential(user, 'code', 'id-token', exchanged.deps), false);
  assert.equal(exchanged.calls.filter(call => call[0] === 'send').length, 1);
});

test('failed Apple exchange or revoke reports manual fallback', async () => {
  const exchange = setup(APPLE_NATIVE_ID, { exchangeStatus: 400 });
  assert.equal(await revokeAppleCredential(user, 'code', 'id', exchange.deps), false);
  assert.equal(exchange.calls.filter(call => call[0] === 'send').length, 1);
  assert.deepEqual(exchange.calls.filter(call => call[0] === 'diagnostic'),
    [['diagnostic', 'authorization_code_exchange', 'invalid_client']]);
  const revoke = setup(APPLE_NATIVE_ID, { revokeStatus: 500 });
  assert.equal(await revokeAppleCredential(user, 'code', 'id', revoke.deps), false);
  assert.equal(revoke.calls.filter(call => call[0] === 'send').length, 2);
  assert.deepEqual(revoke.calls.filter(call => call[0] === 'diagnostic'),
    [['diagnostic', 'token_revocation', 'invalid_grant']]);
});

test('accepts escaped PEM newlines without changing the key material', () => {
  const pem = '-----BEGIN PRIVATE KEY-----\nQUJD\n-----END PRIVATE KEY-----';
  assert.equal(normalizeApplePrivateKey(pem.replaceAll('\n', '\\n')), pem);
  assert.equal(normalizeApplePrivateKey('not a private key'), null);
});
