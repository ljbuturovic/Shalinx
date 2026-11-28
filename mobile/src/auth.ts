import * as AppleAuthentication from 'expo-apple-authentication';
import * as Crypto from 'expo-crypto';
import { makeRedirectUri } from 'expo-auth-session';
import * as WebBrowser from 'expo-web-browser';
import { supabase } from './client';
import { callbackCode, GOOGLE_REDIRECT } from './callback';
import { ensurePkceSha256 } from './pkce';

export async function signInWithGoogle(expectedUserId?: string): Promise<void> {
  const previous = expectedUserId ? (await supabase.auth.getSession()).data.session : null;
  const actualRedirect = makeRedirectUri({ native: GOOGLE_REDIRECT });
  if (actualRedirect !== GOOGLE_REDIRECT) {
    throw new Error('Google sign-in requires an installed Shalinx development or internal build.');
  }
  ensurePkceSha256(globalThis.crypto,
    data => Crypto.digest(Crypto.CryptoDigestAlgorithm.SHA256, data));
  const { data, error } = await supabase.auth.signInWithOAuth({
    provider: 'google', options: { redirectTo: GOOGLE_REDIRECT, skipBrowserRedirect: true,
      ...(expectedUserId ? { queryParams: { prompt: 'select_account' } } : {}) },
  });
  if (error || !data.url) throw new Error('Google sign-in is unavailable.');
  const authorization = new URL(data.url);
  if (authorization.searchParams.get('code_challenge_method')?.toLowerCase() !== 's256') {
    throw new Error('Secure Google sign-in could not start.');
  }
  const result = await WebBrowser.openAuthSessionAsync(data.url, GOOGLE_REDIRECT);
  if (result.type !== 'success') throw new Error('Google sign-in was canceled.');
  const code = callbackCode(result.url);
  const exchanged = await supabase.auth.exchangeCodeForSession(code);
  if (exchanged.error || !exchanged.data.user?.id) throw new Error('Google sign-in could not be verified.');
  if (expectedUserId && exchanged.data.user.id !== expectedUserId) {
    if (previous) await supabase.auth.setSession({ access_token: previous.access_token,
      refresh_token: previous.refresh_token });
    throw new Error('That Google identity belongs to another Shalinx account.');
  }
  const verified = await supabase.auth.getUser();
  if (verified.error || verified.data.user?.id !== exchanged.data.user.id) {
    await supabase.auth.signOut({ scope: 'local' });
    throw new Error('Google account verification failed.');
  }
}

export type AppleProof = { appleCode: string; appleIdentityToken: string };

async function requestAppleCredential() {
  if (!await AppleAuthentication.isAvailableAsync()) throw new Error('Apple sign-in is unavailable on this device.');
  const rawNonce = Array.from(Crypto.getRandomBytes(32), byte => byte.toString(16).padStart(2, '0')).join('');
  const hashedNonce = await Crypto.digestStringAsync(Crypto.CryptoDigestAlgorithm.SHA256, rawNonce);
  const state = Crypto.randomUUID();
  let credential: AppleAuthentication.AppleAuthenticationCredential;
  try {
    credential = await AppleAuthentication.signInAsync({
      nonce: hashedNonce,
      state,
      requestedScopes: [AppleAuthentication.AppleAuthenticationScope.EMAIL],
    });
  } catch (error) {
    if (error && typeof error === 'object' && 'code' in error && error.code === 'ERR_REQUEST_CANCELED') {
      throw new Error('Apple sign-in was canceled.');
    }
    throw new Error('Apple sign-in failed.');
  }
  if (credential.state !== state || !credential.identityToken) {
    throw new Error('Apple sign-in response could not be verified.');
  }
  return { credential, rawNonce, identityToken: credential.identityToken };
}

export async function captureAppleProof(): Promise<AppleProof | null> {
  const { credential, identityToken } = await requestAppleCredential();
  return credential.authorizationCode ?
    { appleCode: credential.authorizationCode, appleIdentityToken: identityToken } : null;
}

export async function signInWithApple(expectedUserId?: string): Promise<AppleProof | null> {
  const previous = expectedUserId ? (await supabase.auth.getSession()).data.session : null;
  const { credential, rawNonce, identityToken } = await requestAppleCredential();
  const exchanged = await supabase.auth.signInWithIdToken({
    provider: 'apple', token: identityToken, nonce: rawNonce,
  });
  if (exchanged.error || !exchanged.data.user?.id) throw new Error('Apple sign-in could not be verified.');
  if (expectedUserId && exchanged.data.user.id !== expectedUserId) {
    if (previous) await supabase.auth.setSession({ access_token: previous.access_token,
      refresh_token: previous.refresh_token });
    throw new Error('That Apple identity belongs to another Shalinx account.');
  }
  const verified = await supabase.auth.getUser();
  if (verified.error || verified.data.user?.id !== exchanged.data.user.id) {
    await supabase.auth.signOut({ scope: 'local' });
    throw new Error('Apple account verification failed.');
  }
  return credential.authorizationCode ?
    { appleCode: credential.authorizationCode, appleIdentityToken: identityToken } : null;
}
