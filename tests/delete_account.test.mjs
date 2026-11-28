import assert from 'node:assert/strict';
import test from 'node:test';
import { createDeletionHandler, recentSignIn, linkedAppleSubject } from
  '../supabase/functions/delete-account/core.js';

const userId = '11111111-1111-4111-8111-111111111111';
const sessionId = '22222222-2222-4222-8222-222222222222';
const jwt = 'e30.e30.e30';
const now = Math.floor(Date.now() / 1000);
const claims = (method = 'oauth', timestamp = now) => ({
  sub: userId, session_id: sessionId, amr: [{ method, timestamp }],
});
const user = { id: userId, identities: [{ provider: 'apple',
  identity_data: { sub: 'apple-subject' } }] };

function fixture(overrides = {}) {
  const calls = [];
  const deps = {
    authenticate: async () => ({ user, claims: claims() }),
    begin: async (...args) => { calls.push(['begin', ...args]); },
    revokeApple: async () => { calls.push(['revoke']); return true; },
    deleteAuth: async id => { calls.push(['delete', id]); },
    confirmGone: async id => { calls.push(['confirm', id]); return true; },
    ...overrides,
  };
  const handler = createDeletionHandler(deps);
  const request = (body = {}, headers = {}) => new Request('https://example.test/delete-account', {
    method: 'POST', headers: { authorization: `Bearer ${jwt}`,
      'content-type': 'application/json', ...headers }, body: JSON.stringify(body),
  });
  return { calls, handler, request };
}

test('requires a user JWT, no client-selected target, and recent non-refresh proof', async () => {
  const f = fixture();
  assert.equal((await f.handler(f.request({}, { authorization: '' }))).status, 401);
  assert.equal((await f.handler(f.request({ userId: 'another-account' }))).status, 400);
  assert.deepEqual(f.calls, []);
  assert.equal(recentSignIn(claims('token_refresh')), false);
  assert.equal(recentSignIn(claims('oauth', now - 301)), false);
  const old = fixture({ authenticate: async () => ({ user, claims: claims('password', now - 301) }) });
  assert.equal((await old.handler(old.request())).status, 403);
  assert.deepEqual(old.calls, []);
  const mismatch = fixture({ authenticate: async () => ({ user, claims: { ...claims(), sub: 'other' } }) });
  assert.equal((await mismatch.handler(mismatch.request())).status, 401);
});

test('cancellation has no server effect; confirmed deletion uses only verified user and session IDs', async () => {
  const f = fixture();
  assert.deepEqual(f.calls, []);
  const response = await f.handler(f.request());
  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), { version: 1, code: 'deleted',
    apple_revocation: 'manual_required' });
  assert.deepEqual(f.calls, [
    ['begin', userId, sessionId], ['delete', userId], ['confirm', userId],
  ]);
});

test('matching linked Apple subject may be revoked, unrelated proof is rejected', async () => {
  assert.equal(linkedAppleSubject(user), 'apple-subject');
  const f = fixture();
  const response = await f.handler(f.request({ appleCode: 'code', appleIdentityToken: 'token' }));
  assert.equal((await response.json()).apple_revocation, 'revoked');
  assert.deepEqual(f.calls.map(call => call[0]), ['begin', 'revoke', 'delete', 'confirm']);
  const withoutApple = fixture({ authenticate: async () => ({ user: { id: userId, identities: [] },
    claims: claims() }) });
  assert.equal((await withoutApple.handler(withoutApple.request({ appleCode: 'code',
    appleIdentityToken: 'token' }))).status, 400);
});

test('Apple revocation failure uses manual fallback while Auth deletion continues', async () => {
  const f = fixture({ revokeApple: async () => { throw new Error('Apple unavailable'); } });
  const response = await f.handler(f.request({ appleCode: 'code', appleIdentityToken: 'token' }));
  assert.equal(response.status, 200);
  assert.equal((await response.json()).apple_revocation, 'manual_required');
  assert.deepEqual(f.calls.map(call => call[0]), ['begin', 'delete', 'confirm']);
});

test('partial Auth failures never report success and retries can resume', async () => {
  let attempts = 0;
  const f = fixture({ deleteAuth: async id => {
    f.calls.push(['delete', id]);
    if (++attempts === 1) throw new Error('temporary failure');
  } });
  assert.equal((await f.handler(f.request())).status, 503);
  const retry = await f.handler(f.request());
  assert.equal(retry.status, 200);
  assert.equal(f.calls.filter(call => call[0] === 'begin').length, 2);
  const unknown = fixture({ confirmGone: async () => false });
  assert.equal((await unknown.handler(unknown.request())).status, 503);
});
