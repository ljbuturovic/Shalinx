import test from 'node:test';
import assert from 'node:assert/strict';
import { bearerJwt, createRecognitionHandler, MAX_AUDIO_BYTES, validWav } from '../supabase/functions/recognize/core.js';

const requestId = '5fbb5b92-c07f-4c28-9a1b-d8d3808798ac';
function wav(seconds = 2) {
  const dataSize = seconds * 88200;
  const bytes = new Uint8Array(44 + dataSize);
  const view = new DataView(bytes.buffer);
  for (const [at, word] of [[0, 'RIFF'], [8, 'WAVE'], [12, 'fmt '], [36, 'data']]) {
    for (let i = 0; i < 4; i++) bytes[at + i] = word.charCodeAt(i);
  }
  view.setUint32(4, 36 + dataSize, true);
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, 44100, true);
  view.setUint32(28, 88200, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  view.setUint32(40, dataSize, true);
  return bytes;
}
function request(bytes = wav(), id = requestId) {
  return new Request('https://example.test/recognize', {
    method: 'POST', headers: { 'content-type': 'audio/wav', 'x-shalinx-request-id': id }, body: bytes,
  });
}
function setup(reservation = { outcome: 'reserved', monthly_remaining: 29 }, body =
  { status: 'success', result: { title: 'Track', artist: 'Band', song_link: 'https://lis.tn/x' } }) {
  let upstreamCalls = 0;
  let reserveCalls = 0;
  const handler = createRecognitionHandler({
    userId: 'verified-user', token: 'server-only-token',
    reserve: async () => { reserveCalls++; return reservation; },
    upstream: async (form) => {
      upstreamCalls++;
      assert.equal(form.get('api_token'), 'server-only-token');
      return Response.json(body);
    },
  });
  return { handler, counts: () => [reserveCalls, upstreamCalls] };
}

test('valid PCM WAV reaches AudD once and returns sanitized match', async () => {
  const { handler, counts } = setup();
  const response = await handler(request());
  const body = await response.json();
  assert.equal(response.status, 200);
  assert.equal(body.code, 'match');
  assert.equal(body.monthly_remaining, 29);
  assert.equal(body.result.artist, 'Band');
  assert.equal(JSON.stringify(body).includes('server-only-token'), false);
  assert.deepEqual(counts(), [1, 1]);
});

test('no match and upstream failure each use a reservation', async () => {
  for (const upstreamBody of [{ status: 'success', result: null }, { status: 'error' }]) {
    const { handler, counts } = setup({ outcome: 'reserved', monthly_remaining: 28 }, upstreamBody);
    const body = await (await handler(request())).json();
    assert.equal(body.code, upstreamBody.status === 'success' ? 'no_match' : 'upstream_failure');
    assert.deepEqual(counts(), [1, 1]);
  }
});

test('reservation outcomes never contact AudD', async () => {
  for (const code of ['duplicate', 'paused', 'consent_required', 'rate_limited', 'monthly_exhausted',
    'global_exhausted', 'unavailable']) {
    const { handler, counts } = setup({ outcome: code });
    const response = await handler(request());
    assert.equal((await response.json()).code, code);
    if (code === 'consent_required') assert.equal(response.status, 403);
    assert.deepEqual(counts(), [1, 0]);
  }
});

test('invalid ID, format and size are rejected before reservation', async () => {
  const { handler, counts } = setup();
  assert.equal((await (await handler(request(wav(), 'bad-id'))).json()).code, 'invalid_request_id');
  const invalid = wav();
  invalid[20] = 3;
  assert.equal(validWav(invalid), false);
  assert.equal((await (await handler(request(invalid))).json()).code, 'invalid_audio');
  assert.equal((await (await handler(request(new Uint8Array(MAX_AUDIO_BYTES + 1)))).json()).code,
    'audio_too_large');
  assert.deepEqual(counts(), [0, 0]);
});

test('database outage and upstream timeout do not retry', async () => {
  let calls = 0;
  const unavailable = createRecognitionHandler({ userId: 'a', token: 'x',
    reserve: async () => { throw Error('database'); }, upstream: async () => { calls++; } });
  assert.equal((await (await unavailable(request())).json()).code, 'unavailable');
  assert.equal(calls, 0);
  const timedOut = createRecognitionHandler({ userId: 'a', token: 'x',
    reserve: async () => ({ outcome: 'reserved', monthly_remaining: 29 }),
    upstream: async () => { calls++; throw Error('timeout'); } });
  assert.equal((await (await timedOut(request())).json()).code, 'upstream_failure');
  assert.equal(calls, 1);
});

test('missing verified identity cannot reserve or contact AudD', async () => {
  let calls = 0;
  const handler = createRecognitionHandler({ userId: '', token: 'server-token',
    reserve: async () => { calls++; return { outcome: 'reserved', monthly_remaining: 0 }; },
    upstream: async () => { calls++; } });
  assert.equal((await (await handler(request())).json()).code, 'unavailable');
  assert.equal(calls, 0);
});

test('publishable key cannot masquerade as a bearer user JWT', () => {
  const headers = new Headers({ apikey: 'sb_publishable_public-value' });
  assert.equal(bearerJwt({ headers }), null);
  headers.set('authorization', 'Bearer sb_publishable_public-value');
  assert.equal(bearerJwt({ headers }), null);
  headers.set('authorization', 'Bearer header.payload.signature');
  assert.equal(bearerJwt({ headers }), 'header.payload.signature');
});

test('concurrent duplicate request IDs invoke upstream at most once', async () => {
  const seen = new Set();
  let upstreamCalls = 0;
  const handler = createRecognitionHandler({ userId: 'verified-user', token: 'server-token',
    reserve: async (user, id) => {
      const key = `${user}:${id}`;
      if (seen.has(key)) return { outcome: 'duplicate' };
      seen.add(key);
      return { outcome: 'reserved', monthly_remaining: 29 };
    },
    upstream: async () => {
      upstreamCalls++;
      return Response.json({ status: 'success', result: null });
    },
  });
  const results = await Promise.all(Array.from({ length: 8 }, () => handler(request())));
  assert.equal(upstreamCalls, 1);
  assert.equal(results.filter((response) => response.status === 409).length, 7);
});
