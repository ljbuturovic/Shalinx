import assert from 'node:assert/strict';
import test from 'node:test';
import { parseRecognition, recognize } from '../recognition';
import { pcmToWav } from '../wav';

const requestId = '123e4567-e89b-42d3-a456-426614174000';
const base = { version: 1, request_id: requestId, monthly_remaining: 29 };

test('maps match, no match, paused, quotas and unknown errors', () => {
  const match = parseRecognition({ ...base, code: 'match', result: {
    title: '夜に駆ける', artist: 'YOASOBI', album: 'THE BOOK', release_date: '2020-01-01', song_link: 'https://lis.tn/a',
  } }, 200, requestId);
  assert.equal(match.kind, 'match');
  if (match.kind === 'match') assert.equal(match.song.title, '夜に駆ける');
  assert.deepEqual(parseRecognition({ ...base, code: 'no_match' }, 200, requestId), { kind: 'no_match', remaining: 29 });
  for (const code of ['paused', 'rate_limited', 'monthly_exhausted', 'global_exhausted',
                      'duplicate', 'consent_required', 'unauthorized', 'unavailable', 'upstream_failure']) {
    const outcome = parseRecognition({ ...base, code }, 503, requestId);
    assert.equal(outcome.kind, 'error');
    if (outcome.kind === 'error') assert.ok(outcome.message.length > 10);
  }
  assert.equal(parseRecognition({ ...base, request_id: 'wrong', code: 'match' }, 200, requestId).kind, 'error');
  assert.equal(parseRecognition({ version: 1, code: 'paused' }, 503, requestId).remaining, null);
});

test('invalid local audio never calls the paid endpoint', async () => {
  let calls = 0;
  const result = await recognize(new Uint8Array([1, 2]), 'token', requestId, 'https://example.test', 'key',
    async () => { calls++; throw new Error('should not call'); });
  assert.equal(calls, 0);
  assert.equal(result.kind, 'error');
});

test('one deliberate attempt makes one raw WAV request and never retries timeout', async () => {
  const pcm = new ArrayBuffer(44100 * 2 * 2);
  const wav = pcmToWav([{ data: pcm, sampleRate: 44100, channels: 1 }]);
  let calls = 0;
  const result = await recognize(wav, 'token', requestId, 'https://example.test', 'key',
    async (_url, init) => {
      calls++;
      assert.equal((init?.headers as Record<string, string>)['Content-Type'], 'audio/wav');
      assert.ok(init?.body instanceof ArrayBuffer);
      return await new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () => reject(new Error('aborted')));
      });
    }, 10);
  assert.equal(calls, 1);
  assert.equal(result.kind, 'error');
});
