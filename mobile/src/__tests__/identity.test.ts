import assert from 'node:assert/strict';
import test from 'node:test';
import { isCurrentAccount } from '../identity';

test('stale asynchronous results cannot attach to a different account or session epoch', () => {
  assert.equal(isCurrentAccount('alice', 1, 'alice', 1), true);
  assert.equal(isCurrentAccount('bob', 2, 'alice', 1), false);
  assert.equal(isCurrentAccount('alice', 3, 'alice', 1), false);
  assert.equal(isCurrentAccount(null, 2, 'alice', 1), false);
});
