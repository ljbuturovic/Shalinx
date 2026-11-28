import { bearerJwt } from '../recognize/core.js';

const RECENT_SECONDS = 300;
const PROOF_METHODS = new Set(['password', 'oauth', 'id_token', 'otp', 'magiclink', 'totp', 'sso/saml']);

export function recentSignIn(claims, nowSeconds = Math.floor(Date.now() / 1000)) {
  if (!claims || typeof claims.sub !== 'string' || typeof claims.session_id !== 'string' ||
      !Array.isArray(claims.amr)) return false;
  return claims.amr.some(entry => PROOF_METHODS.has(entry?.method) &&
    Number.isInteger(entry.timestamp) && entry.timestamp <= nowSeconds + 30 &&
    entry.timestamp >= nowSeconds - RECENT_SECONDS);
}

export function linkedAppleSubject(user) {
  const identities = user?.identities;
  if (!Array.isArray(identities)) return null;
  const apple = identities.filter(identity => identity.provider === 'apple');
  if (apple.length !== 1) return null;
  const providerId = apple[0].provider_id ?? apple[0].identity_data?.sub;
  return typeof providerId === 'string' && providerId ? providerId : null;
}

export function hasAppleIdentity(user) {
  return Array.isArray(user?.identities) &&
    user.identities.some(identity => identity.provider === 'apple');
}

function reply(status, code, extra = {}) {
  return Response.json({ version: 1, code, ...extra }, { status });
}

async function boundedText(stream, maxBytes) {
  if (!stream) throw new Error('empty body');
  const reader = stream.getReader();
  const chunks = [];
  let count = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    count += value.length;
    if (count > maxBytes) {
      await reader.cancel();
      throw new RangeError('body too large');
    }
    chunks.push(value);
  }
  const bytes = new Uint8Array(count);
  let at = 0;
  for (const chunk of chunks) { bytes.set(chunk, at); at += chunk.length; }
  return new TextDecoder('utf-8', { fatal: true }).decode(bytes);
}

export function createDeletionHandler({ authenticate, begin, revokeApple, deleteAuth, confirmGone }) {
  return async request => {
    if (request.method !== 'POST') return reply(405, 'method_not_allowed');
    const jwt = bearerJwt(request);
    if (!jwt) return reply(401, 'unauthorized');
    if (request.headers.get('content-type')?.split(';')[0].trim().toLowerCase() !== 'application/json') {
      return reply(415, 'unsupported_body');
    }
    let body;
    try {
      const value = await boundedText(request.body, 8192);
      body = JSON.parse(value);
      if (!body || typeof body !== 'object' || Array.isArray(body) ||
          Object.keys(body).some(key => !['appleCode', 'appleIdentityToken'].includes(key)) ||
          (body.appleCode !== undefined && (typeof body.appleCode !== 'string' || body.appleCode.length > 4096)) ||
          (body.appleIdentityToken !== undefined &&
            (typeof body.appleIdentityToken !== 'string' || body.appleIdentityToken.length > 4096))) {
        return reply(400, 'invalid_body');
      }
    } catch (error) { return reply(error instanceof RangeError ? 413 : 400,
      error instanceof RangeError ? 'body_too_large' : 'invalid_body'); }

    let user, claims;
    try {
      ({ user, claims } = await authenticate(jwt));
    } catch (_) { return reply(503, 'auth_unavailable'); }
    if (!user?.id || claims?.sub !== user.id) return reply(401, 'unauthorized');
    if (!recentSignIn(claims)) return reply(403, 'reauthentication_required');
    if ((body.appleCode || body.appleIdentityToken) &&
        (!body.appleCode || !body.appleIdentityToken || !hasAppleIdentity(user))) {
      return reply(400, 'invalid_apple_proof');
    }

    try { await begin(user.id, claims.session_id); }
    catch (_) { return reply(503, 'deletion_not_started'); }

    let appleRevocation = 'not_linked';
    if (hasAppleIdentity(user)) {
      appleRevocation = 'manual_required';
      if (body.appleCode && body.appleIdentityToken) {
        try {
          if (await revokeApple(user, body.appleCode, body.appleIdentityToken)) {
            appleRevocation = 'revoked';
          }
        } catch (_) { /* Account deletion proceeds; manual Apple revocation is required. */ }
      }
    }

    try { await deleteAuth(user.id); }
    catch (_) { return reply(503, 'deletion_pending', { apple_revocation: appleRevocation }); }
    try {
      if (!await confirmGone(user.id)) return reply(503, 'deletion_unconfirmed',
        { apple_revocation: appleRevocation });
    } catch (_) { return reply(503, 'deletion_unconfirmed',
      { apple_revocation: appleRevocation }); }
    if (hasAppleIdentity(user)) console.info(`apple_revocation=${appleRevocation}`);
    return reply(200, 'deleted', { apple_revocation: appleRevocation });
  };
}
