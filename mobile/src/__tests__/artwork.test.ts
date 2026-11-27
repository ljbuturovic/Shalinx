import assert from 'node:assert/strict';
import test from 'node:test';
import { artworkUrl } from '../artwork';

test('AudD song links map to the same thumbnail URL as Linux', () => {
  assert.equal(artworkUrl('https://lis.tn/LtHzxs'), 'https://lis.tn/LtHzxs?thumb');
  assert.equal(artworkUrl('https://lis.tn/Track?foo=1'), 'https://lis.tn/Track?foo=1&thumb');
  assert.equal(artworkUrl('https://other.example/Track'), null);
  assert.equal(artworkUrl(null), null);
});
