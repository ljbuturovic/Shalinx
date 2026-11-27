// Mirrors supabase/functions/recognize/core.js validWav before any paid request.
export const MAX_AUDIO_BYTES = 2 * 1024 * 1024;
const RATE = 44100;
const BYTE_RATE = RATE * 2;

export type PcmChunk = { data: ArrayBuffer; sampleRate: number; channels: number };

export function validWav(bytes: Uint8Array): boolean {
  if (bytes.length < 44 || bytes.length > MAX_AUDIO_BYTES) return false;
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const ascii = (at: number, value: string) =>
    [...value].every((char, i) => bytes[at + i] === char.charCodeAt(0));
  if (!ascii(0, 'RIFF') || !ascii(8, 'WAVE') || view.getUint32(4, true) + 8 !== bytes.length) return false;
  let offset = 12;
  let format = false;
  let seenFormat = false;
  let dataBytes = 0;
  while (offset + 8 <= bytes.length) {
    const size = view.getUint32(offset + 4, true);
    const start = offset + 8;
    if (size > bytes.length - start) return false;
    if (ascii(offset, 'fmt ')) {
      if (seenFormat || size < 16) return false;
      seenFormat = true;
      format = view.getUint16(start, true) === 1 &&
        view.getUint16(start + 2, true) === 1 &&
        view.getUint32(start + 4, true) === RATE &&
        view.getUint32(start + 8, true) === BYTE_RATE &&
        view.getUint16(start + 12, true) === 2 &&
        view.getUint16(start + 14, true) === 16;
    } else if (ascii(offset, 'data')) {
      if (dataBytes) return false;
      dataBytes = size;
    }
    offset = start + size + (size % 2);
  }
  const seconds = dataBytes / BYTE_RATE;
  return format && dataBytes % 2 === 0 && seconds >= 2 && seconds <= 12 && offset === bytes.length;
}

export function pcmToWav(chunks: PcmChunk[]): Uint8Array {
  if (!chunks.length) throw new Error('No microphone audio was captured.');
  const { sampleRate, channels } = chunks[0];
  if (!Number.isInteger(sampleRate) || sampleRate < 8000 || sampleRate > 192000 ||
      !Number.isInteger(channels) || channels < 1 || channels > 2) {
    throw new Error('Unsupported microphone format.');
  }
  let frames = 0;
  for (const chunk of chunks) {
    if (chunk.sampleRate !== sampleRate || chunk.channels !== channels ||
        chunk.data.byteLength % (channels * 2) !== 0) {
      throw new Error('Microphone format changed during recording.');
    }
    frames += chunk.data.byteLength / (channels * 2);
  }
  if (frames / sampleRate < 2 || frames / sampleRate > 12) {
    throw new Error('Record between 2 and 12 seconds.');
  }
  const mono = new Int16Array(frames);
  let index = 0;
  for (const chunk of chunks) {
    const view = new DataView(chunk.data);
    for (let at = 0; at < chunk.data.byteLength; at += channels * 2) {
      let sum = 0;
      for (let channel = 0; channel < channels; channel++) sum += view.getInt16(at + channel * 2, true);
      mono[index++] = Math.round(sum / channels);
    }
  }
  const outputFrames = Math.round(frames * RATE / sampleRate);
  const dataBytes = outputFrames * 2;
  if (dataBytes + 44 > MAX_AUDIO_BYTES) throw new Error('Recording is too large.');
  const wav = new Uint8Array(dataBytes + 44);
  const view = new DataView(wav.buffer);
  const label = (at: number, value: string) => [...value].forEach((char, i) => { wav[at + i] = char.charCodeAt(0); });
  label(0, 'RIFF'); view.setUint32(4, wav.length - 8, true); label(8, 'WAVE');
  label(12, 'fmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true);
  view.setUint16(22, 1, true); view.setUint32(24, RATE, true);
  view.setUint32(28, BYTE_RATE, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  label(36, 'data'); view.setUint32(40, dataBytes, true);
  for (let i = 0; i < outputFrames; i++) {
    const position = i * sampleRate / RATE;
    const lower = Math.min(Math.floor(position), frames - 1);
    const upper = Math.min(lower + 1, frames - 1);
    const sample = Math.round(mono[lower] + (mono[upper] - mono[lower]) * (position - lower));
    view.setInt16(44 + i * 2, sample, true);
  }
  if (!validWav(wav)) throw new Error('Microphone audio did not pass WAV validation.');
  return wav;
}
