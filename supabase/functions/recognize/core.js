// HTTP behavior shared by the deployed function and its local, no-AudD tests.
export const MAX_AUDIO_BYTES = 2 * 1024 * 1024;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export function bearerJwt(request) {
  const authorization = request.headers.get("authorization") || "";
  const match = /^Bearer ([A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)$/.exec(authorization);
  return match ? match[1] : null;
}

function reply(status, code, requestId, extra = {}) {
  return Response.json({ version: 1, request_id: requestId, code, ...extra }, { status });
}

async function boundedBytes(stream, limit) {
  if (!stream) throw new Error("empty body");
  const reader = stream.getReader();
  const chunks = [];
  let length = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    length += value.length;
    if (length > limit) {
      await reader.cancel();
      throw new RangeError("body too large");
    }
    chunks.push(value);
  }
  const bytes = new Uint8Array(length);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.length;
  }
  return bytes;
}

export function validWav(bytes) {
  if (bytes.length < 44) return false;
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const ascii = (at, value) => value.split("").every((char, i) => bytes[at + i] === char.charCodeAt(0));
  if (!ascii(0, "RIFF") || !ascii(8, "WAVE") || view.getUint32(4, true) + 8 !== bytes.length) return false;
  let offset = 12;
  let format = false;
  let seenFormat = false;
  let dataBytes = 0;
  while (offset + 8 <= bytes.length) {
    const size = view.getUint32(offset + 4, true);
    const start = offset + 8;
    if (size > bytes.length - start) return false;
    if (ascii(offset, "fmt ")) {
      if (seenFormat || size < 16) return false;
      seenFormat = true;
      format = view.getUint16(start, true) === 1 &&
        view.getUint16(start + 2, true) === 1 &&
        view.getUint32(start + 4, true) === 44100 &&
        view.getUint32(start + 8, true) === 88200 &&
        view.getUint16(start + 12, true) === 2 &&
        view.getUint16(start + 14, true) === 16;
    } else if (ascii(offset, "data")) {
      if (dataBytes) return false;
      dataBytes = size;
    }
    offset = start + size + (size % 2);
  }
  const seconds = dataBytes / 88200;
  return format && dataBytes % 2 === 0 && seconds >= 2 && seconds <= 12 && offset === bytes.length;
}

function sanitizedResult(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  if (typeof value.title !== "string" || !value.title ||
      typeof value.artist !== "string" || !value.artist) return null;
  const result = {};
  for (const field of ["title", "artist", "album", "release_date", "song_link", "label", "timecode"]) {
    if (typeof value[field] === "string") result[field] = value[field].slice(0, 2048);
  }
  return result;
}

export function createRecognitionHandler({ reserve, upstream, token, userId }) {
  return async (request) => {
    const requestId = request.headers.get("x-shalinx-request-id") || "";
    if (request.method !== "POST") return reply(405, "method_not_allowed", requestId);
    if (!UUID.test(requestId)) return reply(400, "invalid_request_id", requestId);
    if (request.headers.get("content-type")?.toLowerCase() !== "audio/wav") {
      return reply(415, "unsupported_audio", requestId);
    }
    if (!userId || !token) return reply(503, "unavailable", requestId);
    const declared = Number(request.headers.get("content-length"));
    if (declared > MAX_AUDIO_BYTES) return reply(413, "audio_too_large", requestId);
    let audio;
    try {
      audio = await boundedBytes(request.body, MAX_AUDIO_BYTES);
    } catch (error) {
      return reply(error instanceof RangeError ? 413 : 400,
        error instanceof RangeError ? "audio_too_large" : "invalid_audio", requestId);
    }
    if (!validWav(audio)) return reply(400, "invalid_audio", requestId);

    let reservation;
    try {
      reservation = await reserve(userId, requestId);
    } catch (_) {
      return reply(503, "unavailable", requestId);
    }
    const outcome = reservation?.outcome;
    if (outcome === "reserved" &&
        (!Number.isInteger(reservation.monthly_remaining) || reservation.monthly_remaining < 0)) {
      return reply(503, "unavailable", requestId);
    }
    if (outcome !== "reserved") {
      const statuses = { duplicate: 409, account_deleting: 403, consent_required: 403,
        paused: 503, rate_limited: 429,
        monthly_exhausted: 429, global_exhausted: 503 };
      return reply(statuses[outcome] || 503, outcome || "unavailable", requestId,
        Number.isInteger(reservation?.monthly_remaining) ?
          { monthly_remaining: reservation.monthly_remaining } : {});
    }
    const remaining = { monthly_remaining: reservation.monthly_remaining };
    try {
      const form = new FormData();
      form.append("api_token", token);
      form.append("file", new Blob([audio], { type: "audio/wav" }), "capture.wav");
      const response = await upstream(form);
      if (!response.ok) return reply(502, "upstream_failure", requestId, remaining);
      const body = JSON.parse(new TextDecoder().decode(await boundedBytes(response.body, 256 * 1024)));
      if (body?.status !== "success") return reply(502, "upstream_failure", requestId, remaining);
      if (body.result == null || (Array.isArray(body.result) && body.result.length === 0)) {
        return reply(200, "no_match", requestId, remaining);
      }
      const result = sanitizedResult(body.result);
      if (!result) return reply(502, "upstream_failure", requestId, remaining);
      return reply(200, "match", requestId, { ...remaining, result });
    } catch (_) {
      return reply(502, "upstream_failure", requestId, remaining);
    }
  };
}
