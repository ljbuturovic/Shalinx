import assert from 'node:assert/strict';
import test from 'node:test';
import type { SupabaseClient } from '@supabase/supabase-js';
import { acceptPolicy, fetchPolicyStatus } from '../policy';

const version = '2026-11-27';
const fakeClient = (rpc: (name: string, params?: unknown) => Promise<unknown>) =>
  ({ rpc } as unknown as SupabaseClient);

test('reads account-level version and acceptance from Supabase', async () => {
  const client = fakeClient(async name => {
    assert.equal(name, 'account_policy_status');
    return { data: [{ policy_version: version, accepted: true, enforcement_enabled: false }], error: null };
  });
  assert.deepEqual(await fetchPolicyStatus(client),
    { version, accepted: true, enforcementEnabled: false });
});

test('requires three explicit confirmations before writing and confirms server result', async () => {
  const calls: string[] = [];
  const client = fakeClient(async (name, params) => {
    calls.push(name);
    if (name === 'accept_account_policy') {
      assert.deepEqual(params, { p_expected_user_id: 'user-a', p_policy_version: version, p_age_16_plus: true,
        p_terms_accepted: true, p_privacy_acknowledged: true });
      return { error: null };
    }
    return { data: [{ policy_version: version, accepted: true, enforcement_enabled: true }], error: null };
  });
  await assert.rejects(acceptPolicy(client, 'user-a', version, { age: true, terms: true, privacy: false }));
  assert.deepEqual(calls, []);
  assert.equal((await acceptPolicy(client, 'user-a', version, { age: true, terms: true, privacy: true })).accepted, true);
  assert.deepEqual(calls, ['accept_account_policy', 'account_policy_status']);
});

test('does not claim acceptance when the server rejects or changes the version', async () => {
  const client = fakeClient(async name => name === 'accept_account_policy' ? { error: null } :
    { data: [{ policy_version: 'next-version', accepted: false, enforcement_enabled: true }], error: null });
  await assert.rejects(acceptPolicy(client, 'user-a', version, { age: true, terms: true, privacy: true }));
});
