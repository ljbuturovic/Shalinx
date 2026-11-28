import assert from 'node:assert/strict';
import test from 'node:test';
import { clearDeletedAccountLocal, deleteAccount } from '../accountDeletion';

test('confirmed deletion attempts every account-scoped cache and credential cleanup', async () => {
  const calls: string[] = [];
  const complete = await clearDeletedAccountLocal('owner-a', {
    clearPending: async id => { calls.push(`pending:${id}`); },
    clearPendingDeletes: async id => { calls.push(`tombstones:${id}`); },
    signOut: async () => { calls.push('signout'); },
    clearSavedSession: async () => { calls.push('credentials'); },
  });
  assert.equal(complete, true);
  assert.deepEqual(calls, ['pending:owner-a', 'tombstones:owner-a', 'signout', 'credentials']);

  calls.length = 0;
  const partial = await clearDeletedAccountLocal('owner-a', {
    clearPending: async () => { calls.push('pending'); throw new Error('storage failure'); },
    clearPendingDeletes: async () => { calls.push('tombstones'); },
    signOut: async () => { calls.push('signout'); },
    clearSavedSession: async () => { calls.push('credentials'); },
  });
  assert.equal(partial, false);
  assert.deepEqual(calls, ['pending', 'tombstones', 'signout', 'credentials']);
});

test('account deletion sends a user token and no client-selected user ID', async () => {
  const send = (async (url: string, options: RequestInit) => {
    assert.equal(url, 'https://example.supabase.co/functions/v1/delete-account');
    assert.equal(options.headers && (options.headers as Record<string, string>).Authorization,
      'Bearer user-jwt');
    assert.deepEqual(JSON.parse(String(options.body)), {});
    return new Response(JSON.stringify({ version: 1, code: 'deleted',
      apple_revocation: 'manual_required' }), { status: 200 });
  }) as typeof fetch;
  assert.deepEqual(await deleteAccount('user-jwt', 'https://example.supabase.co', 'public-key',
    null, send), { code: 'deleted', appleRevocation: 'manual_required' });
});

test('unconfirmed, failed and stale-proof responses are never treated as deleted', async () => {
  for (const [status, code, expected] of [
    [503, 'deletion_pending', 'pending'],
    [503, 'deletion_unconfirmed', 'pending'],
    [403, 'reauthentication_required', 'reauthentication_required'],
    [401, 'unauthorized', 'unavailable'],
  ] as const) {
    const send = (async () => new Response(JSON.stringify({ version: 1, code }),
      { status })) as typeof fetch;
    assert.equal((await deleteAccount('token', 'https://example.test', 'key', null, send)).code,
      expected);
  }
});
