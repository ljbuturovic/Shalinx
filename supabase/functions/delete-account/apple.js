import { linkedAppleSubject } from './core.js';

export const APPLE_ISSUER = 'https://appleid.apple.com';
export const APPLE_NATIVE_ID = 'com.buturovic.shalinx';
export const APPLE_WEB_ID = 'com.buturovic.shalinx.web';
const OAUTH_ERRORS = new Set(['invalid_request', 'invalid_client', 'invalid_grant',
  'unauthorized_client', 'unsupported_grant_type', 'invalid_scope']);

export function normalizeApplePrivateKey(raw) {
  const pem = String(raw).trim().replaceAll('\\r\\n', '\n').replaceAll('\\n', '\n')
    .replaceAll('\r\n', '\n');
  return /^-----BEGIN PRIVATE KEY-----\n[A-Za-z0-9+/=\n]+\n-----END PRIVATE KEY-----$/.test(pem)
    ? pem : null;
}

async function oauthError(response) {
  try {
    const body = await response.json();
    return OAUTH_ERRORS.has(body?.error) ? body.error : 'unknown';
  } catch { return 'unknown'; }
}

export async function revokeAppleCredential(user, authorizationCode, identityToken, {
  verifyIdentityToken, clientSecret, send, diagnostic = () => {},
}) {
  const expectedSubject = linkedAppleSubject(user);
  if (!expectedSubject) { diagnostic('linked_subject_missing'); return false; }
  let verified;
  try { verified = await verifyIdentityToken(identityToken, [APPLE_NATIVE_ID, APPLE_WEB_ID]); }
  catch { diagnostic('identity_token_verification'); return false; }
  const clientId = String(verified.aud);
  if (verified.sub !== expectedSubject || ![APPLE_NATIVE_ID, APPLE_WEB_ID].includes(clientId)) {
    diagnostic('identity_subject_or_audience_mismatch'); return false;
  }
  let secret;
  try { secret = await clientSecret(clientId); }
  catch (error) {
    const stage = error instanceof Error && ['client_secret_configuration', 'private_key_format',
      'private_key_import', 'client_secret_sign'].includes(error.message)
      ? error.message : 'client_secret_generation';
    diagnostic(stage); return false;
  }
  if (!secret) { diagnostic('client_secret_unavailable'); return false; }
  let exchange;
  try {
    exchange = await send(`${APPLE_ISSUER}/auth/token`, {
      method: 'POST', redirect: 'error', signal: AbortSignal.timeout(10_000),
      headers: { 'content-type': 'application/x-www-form-urlencoded' },
      body: new URLSearchParams({ client_id: clientId, client_secret: secret,
        code: authorizationCode, grant_type: 'authorization_code' }),
    });
  } catch { diagnostic('authorization_code_exchange_network'); return false; }
  if (!exchange.ok) {
    diagnostic('authorization_code_exchange', await oauthError(exchange)); return false;
  }
  let tokens;
  try { tokens = await exchange.json(); }
  catch { diagnostic('authorization_code_exchange_response'); return false; }
  if (typeof tokens?.id_token !== 'string' ||
      (typeof tokens?.refresh_token !== 'string' && typeof tokens?.access_token !== 'string')) {
    diagnostic('authorization_code_exchange_response'); return false;
  }
  let exchanged;
  try { exchanged = await verifyIdentityToken(tokens.id_token, clientId); }
  catch { diagnostic('exchanged_identity_token_verification'); return false; }
  if (exchanged.sub !== expectedSubject || String(exchanged.aud) !== clientId) {
    diagnostic('exchanged_subject_or_audience_mismatch'); return false;
  }
  const refresh = typeof tokens.refresh_token === 'string';
  let revoke;
  try {
    revoke = await send(`${APPLE_ISSUER}/auth/revoke`, {
      method: 'POST', redirect: 'error', signal: AbortSignal.timeout(10_000),
      headers: { 'content-type': 'application/x-www-form-urlencoded' },
      body: new URLSearchParams({ client_id: clientId, client_secret: secret,
        token: refresh ? tokens.refresh_token : tokens.access_token,
        token_type_hint: refresh ? 'refresh_token' : 'access_token' }),
    });
  } catch { diagnostic('token_revocation_network'); return false; }
  if (revoke.status !== 200) {
    diagnostic('token_revocation', await oauthError(revoke)); return false;
  }
  return true;
}
