import { linkedAppleSubject } from './core.js';

export const APPLE_ISSUER = 'https://appleid.apple.com';
export const APPLE_NATIVE_ID = 'com.buturovic.shalinx';
export const APPLE_WEB_ID = 'com.buturovic.shalinx.web';

export async function revokeAppleCredential(user, authorizationCode, identityToken, {
  verifyIdentityToken, clientSecret, send,
}) {
  const expectedSubject = linkedAppleSubject(user);
  if (!expectedSubject) return false;
  const verified = await verifyIdentityToken(identityToken, [APPLE_NATIVE_ID, APPLE_WEB_ID]);
  const clientId = String(verified.aud);
  if (verified.sub !== expectedSubject || ![APPLE_NATIVE_ID, APPLE_WEB_ID].includes(clientId)) {
    return false;
  }
  const secret = await clientSecret(clientId);
  if (!secret) return false;
  const exchange = await send(`${APPLE_ISSUER}/auth/token`, {
    method: 'POST', redirect: 'error', signal: AbortSignal.timeout(10_000),
    headers: { 'content-type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ client_id: clientId, client_secret: secret,
      code: authorizationCode, grant_type: 'authorization_code' }),
  });
  if (!exchange.ok) return false;
  const tokens = await exchange.json();
  if (typeof tokens?.id_token !== 'string' ||
      (typeof tokens?.refresh_token !== 'string' && typeof tokens?.access_token !== 'string')) {
    return false;
  }
  const exchanged = await verifyIdentityToken(tokens.id_token, clientId);
  if (exchanged.sub !== expectedSubject || String(exchanged.aud) !== clientId) return false;
  const refresh = typeof tokens.refresh_token === 'string';
  const revoke = await send(`${APPLE_ISSUER}/auth/revoke`, {
    method: 'POST', redirect: 'error', signal: AbortSignal.timeout(10_000),
    headers: { 'content-type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ client_id: clientId, client_secret: secret,
      token: refresh ? tokens.refresh_token : tokens.access_token,
      token_type_hint: refresh ? 'refresh_token' : 'access_token' }),
  });
  return revoke.status === 200;
}
