import assert from 'node:assert/strict';
import test from 'node:test';
import { webcrypto } from 'node:crypto';
import { GoTrueClient } from '@supabase/auth-js';
import { ensurePkceSha256 } from '../pkce';

test('installs an S256 digest for a runtime with random values but no subtle API', async () => {
  const target = { getRandomValues: webcrypto.getRandomValues.bind(webcrypto) } as unknown as Crypto;
  ensurePkceSha256(target, data => webcrypto.subtle.digest('SHA-256', new Uint8Array(data as ArrayBuffer)));
  const digest = await target.subtle.digest('SHA-256', new TextEncoder().encode('abc'));
  assert.equal(Buffer.from(digest).toString('hex'),
    'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad');
  assert.throws(() => { void target.subtle.digest('SHA-1', new Uint8Array()); }, /Unsupported PKCE digest/);
});

test('Supabase OAuth URL uses an S256 challenge with the configured PKCE flow', async () => {
  const values = new Map<string, string>();
  const auth = new GoTrueClient({
    url: 'https://example.supabase.co/auth/v1',
    flowType: 'pkce',
    storage: {
      getItem: async key => values.get(key) ?? null,
      setItem: async (key, value) => { values.set(key, value); },
      removeItem: async key => { values.delete(key); },
    },
  });
  const { data, error } = await auth.signInWithOAuth({ provider: 'google', options: {
    redirectTo: 'shalinx://auth/callback', skipBrowserRedirect: true,
    queryParams: { prompt: 'select_account' },
  } });
  assert.equal(error, null);
  const url = new URL(data.url!);
  assert.equal(url.searchParams.get('code_challenge_method'), 's256');
  assert.equal(url.searchParams.get('redirect_to'), 'shalinx://auth/callback');
  assert.equal(url.searchParams.get('prompt'), 'select_account');
  assert.ok(url.searchParams.get('code_challenge'));
});
