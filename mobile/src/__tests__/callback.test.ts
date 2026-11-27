import assert from 'node:assert/strict';
import test from 'node:test';
import { callbackCode } from '../callback';

test('only exact custom scheme, host and path with one code is accepted', () => {
  assert.equal(callbackCode('shalinx://auth/callback?code=one'), 'one');
  for (const url of [
    'https://auth/callback?code=one', 'shalinx://other/callback?code=one',
    'shalinx://auth/other?code=one', 'shalinx://auth/callback#access_token=x',
    'shalinx://auth/callback?code=one&code=two', 'shalinx://auth/callback?code=',
    'shalinx://auth/callback?error=access_denied',
  ]) assert.throws(() => callbackCode(url));
});
