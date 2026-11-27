export const GOOGLE_REDIRECT = 'shalinx://auth/callback';

export function callbackCode(url: string): string {
  const callback = new URL(url);
  if (callback.protocol !== 'shalinx:' || callback.hostname !== 'auth' ||
      callback.pathname !== '/callback' || callback.hash) {
    throw new Error('The sign-in callback was not expected.');
  }
  if (callback.searchParams.has('error')) throw new Error('Google sign-in was canceled or denied.');
  const codes = callback.searchParams.getAll('code');
  if (codes.length !== 1 || !codes[0]) throw new Error('The sign-in response was incomplete.');
  return codes[0];
}
