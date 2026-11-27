// Hermes provides random values and TextEncoder, but may not expose WebCrypto's
// subtle.digest. Supabase Auth needs this method to generate an S256 challenge.
export function ensurePkceSha256(
  target: Crypto | undefined,
  digestSha256: (data: BufferSource) => Promise<ArrayBuffer>,
): void {
  if (!target?.getRandomValues || typeof TextEncoder === 'undefined') {
    throw new Error('Secure Google sign-in is unavailable on this device.');
  }
  if (target.subtle) return;
  Object.defineProperty(target, 'subtle', {
    configurable: true,
    value: {
      digest(algorithm: AlgorithmIdentifier, data: BufferSource): Promise<ArrayBuffer> {
        if (algorithm !== 'SHA-256') throw new Error('Unsupported PKCE digest.');
        return digestSha256(data);
      },
    },
  });
}
