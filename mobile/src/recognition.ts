import { MAX_AUDIO_BYTES, validWav } from './wav';

export type Song = {
  title: string;
  artist: string;
  album: string | null;
  release_date: string | null;
  song_link: string | null;
  label?: string;
  timecode?: string;
};
export type RecognitionOutcome = { kind: 'match'; song: Song; remaining: number | null } |
  { kind: 'no_match'; remaining: number | null } |
  { kind: 'error'; message: string; remaining: number | null };

const messages: Record<string, string> = {
  paused: 'Recognition is temporarily paused.',
  rate_limited: 'Please wait a minute before trying again.',
  monthly_exhausted: 'Your monthly recognition allowance is used up.',
  global_exhausted: 'Recognition is temporarily unavailable.',
  duplicate: 'This attempt was already submitted. Start a new identification if needed.',
  consent_required: 'Confirm age 16+, Terms and Privacy Policy in Account settings before identifying songs.',
  unauthorized: 'Your session expired. Sign in again.',
  unavailable: 'Recognition is temporarily unavailable.',
  upstream_failure: 'Recognition failed. This attempt may count toward your allowance.',
  invalid_audio: 'The microphone recording was rejected. Try again.',
  audio_too_large: 'The recording is too long.',
  invalid_request_id: 'Could not start recognition. Try again.',
  unsupported_audio: 'The recording format was rejected.',
};

export function parseRecognition(body: unknown, httpStatus: number, requestId: string): RecognitionOutcome {
  if (!body || typeof body !== 'object' || Array.isArray(body)) {
    return { kind: 'error', message: 'Recognition returned an unreadable response.', remaining: null };
  }
  const value = body as Record<string, unknown>;
  const remaining = Number.isInteger(value.monthly_remaining) && Number(value.monthly_remaining) >= 0
    ? Number(value.monthly_remaining) : null;
  if (value.version !== 1 || (value.request_id != null && value.request_id !== requestId)) {
    return { kind: 'error', message: 'Recognition returned an unexpected response.', remaining };
  }
  if (httpStatus === 200 && value.code === 'no_match') return { kind: 'no_match', remaining };
  if (httpStatus === 200 && value.code === 'match') {
    const result = value.result;
    if (result && typeof result === 'object' && !Array.isArray(result)) {
      const fields = result as Record<string, unknown>;
      if (typeof fields.title === 'string' && fields.title && typeof fields.artist === 'string' && fields.artist) {
        const optional = (name: string) => typeof fields[name] === 'string' ? String(fields[name]) : null;
        return { kind: 'match', remaining, song: {
          title: fields.title, artist: fields.artist, album: optional('album'),
          release_date: optional('release_date'), song_link: optional('song_link'),
          ...(optional('label') ? { label: optional('label')! } : {}),
          ...(optional('timecode') ? { timecode: optional('timecode')! } : {}),
        } };
      }
    }
  }
  return { kind: 'error', remaining,
    message: messages[String(value.code)] ?? 'Recognition is unavailable. Try again later.' };
}

export async function recognize(
  wav: Uint8Array, token: string, requestId: string, url: string, key: string,
  send: typeof fetch = fetch, timeoutMs = 20_000,
): Promise<RecognitionOutcome> {
  if (!validWav(wav) || wav.byteLength > MAX_AUDIO_BYTES) {
    return { kind: 'error', message: 'Recording failed local WAV validation.', remaining: null };
  }
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    // React Native fetch accepts ArrayBuffer as the binary request body.
    const request = async () => {
      const response = await send(`${url}/functions/v1/recognize`, {
        method: 'POST',
        headers: { 'Content-Type': 'audio/wav', apikey: key,
          Authorization: `Bearer ${token}`, 'x-shalinx-request-id': requestId },
        body: wav.buffer.slice(wav.byteOffset, wav.byteOffset + wav.byteLength) as ArrayBuffer,
        signal: controller.signal,
      });
      return { body: await response.json(), status: response.status };
    };
    const timeout = new Promise<never>((_resolve, reject) => {
      timer = setTimeout(() => {
        controller.abort();
        reject(new Error('Recognition timed out'));
      }, timeoutMs);
    });
    const response = await Promise.race([request(), timeout]);
    return parseRecognition(response.body, response.status, requestId);
  } catch {
    return { kind: 'error', message: 'Connection failed. This attempt may have counted; it will not retry automatically.', remaining: null };
  } finally {
    if (timer) clearTimeout(timer);
  }
}
