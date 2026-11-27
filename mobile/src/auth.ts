import * as AppleAuthentication from 'expo-apple-authentication';
import * as Crypto from 'expo-crypto';
import { makeRedirectUri } from 'expo-auth-session';
import * as WebBrowser from 'expo-web-browser';
import { supabase } from './client';
import { callbackCode, GOOGLE_REDIRECT } from './callback';
import { ensurePkceSha256 } from './pkce';

export async function signInWithGoogle(): Promise<void> {
  const actualRedirect = makeRedirectUri({ native: GOOGLE_REDIRECT });
  if (actualRedirect !== GOOGLE_REDIRECT) {
    throw new Error('Google sign-in requires an installed Shalinx development or internal build.');
  }
  ensurePkceSha256(globalThis.crypto,
    data => Crypto.digest(Crypto.CryptoDigestAlgorithm.SHA256, data));
  const { data, error } = await supabase.auth.signInWithOAuth({
    provider: 'google', options: { redirectTo: GOOGLE_REDIRECT, skipBrowserRedirect: true },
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
  const verified = await supabase.auth.getUser();
  if (verified.error || verified.data.user?.id !== exchanged.data.user.id) {
    await supabase.auth.signOut({ scope: 'local' });
    throw new Error('Google account verification failed.');
  }
}

export async function signInWithApple(): Promise<void> {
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
  const exchanged = await supabase.auth.signInWithIdToken({
    provider: 'apple', token: credential.identityToken, nonce: rawNonce,
  });
  if (exchanged.error || !exchanged.data.user?.id) throw new Error('Apple sign-in could not be verified.');
  const verified = await supabase.auth.getUser();
  if (verified.error || verified.data.user?.id !== exchanged.data.user.id) {
    await supabase.auth.signOut({ scope: 'local' });
    throw new Error('Apple account verification failed.');
  }
}
