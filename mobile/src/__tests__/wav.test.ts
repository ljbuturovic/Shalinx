import assert from 'node:assert/strict';
import test from 'node:test';
import { pcmToWav, validWav } from '../wav';
import { validWav as serverValidWav } from '../../../supabase/functions/recognize/core.js';

function chunk(seconds: number, sampleRate = 44100, channels = 1) {
  const data = new ArrayBuffer(seconds * sampleRate * channels * 2);
  const view = new DataView(data);
  for (let at = 0; at < data.byteLength; at += 2) view.setInt16(at, 1000, true);
  return { data, sampleRate, channels };
}

test('constructs exact 44.1 kHz mono PCM WAV accepted by server validator', () => {
  const wav = pcmToWav([chunk(10)]);
  const view = new DataView(wav.buffer);
  assert.equal(wav.byteLength, 882044);
  assert.equal(view.getUint16(20, true), 1);
  assert.equal(view.getUint16(22, true), 1);
  assert.equal(view.getUint32(24, true), 44100);
  assert.equal(view.getUint32(28, true), 88200);
  assert.equal(view.getUint16(32, true), 2);
  assert.equal(view.getUint16(34, true), 16);
  assert.equal(validWav(wav), true);
  assert.equal(serverValidWav(wav), true);
});

test('resamples actual 48 kHz stereo microphone bytes into server format', () => {
  const wav = pcmToWav([chunk(2, 48000, 2)]);
  assert.equal(wav.byteLength, 176444);
  assert.equal(validWav(wav), true);
  assert.equal(serverValidWav(wav), true);
});

test('rejects malformed headers, RIFF lengths, format and duration', () => {
  const wav = pcmToWav([chunk(2)]);
  const badRiff = wav.slice(); badRiff[0] = 0;
  assert.equal(validWav(badRiff), false);
  const badLength = wav.slice(); new DataView(badLength.buffer).setUint32(4, 1, true);
  assert.equal(validWav(badLength), false);
  const badRate = wav.slice(); new DataView(badRate.buffer).setUint32(24, 48000, true);
  assert.equal(validWav(badRate), false);
  const badFormat = wav.slice(); new DataView(badFormat.buffer).setUint16(20, 3, true);
  assert.equal(validWav(badFormat), false);
  const missingData = wav.slice(0, 44);
  new DataView(missingData.buffer).setUint32(4, 36, true);
  new DataView(missingData.buffer).setUint32(40, 0, true);
  assert.equal(validWav(missingData), false);
  assert.throws(() => pcmToWav([chunk(1)]), /between 2 and 12/);
  assert.throws(() => pcmToWav([chunk(13)]), /between 2 and 12/);
});

test('rejects recording format changes across buffers', () => {
  assert.throws(() => pcmToWav([chunk(1), chunk(1, 48000)]), /format changed/);
});
