# Shalinx browser sign-in setup (v0.4)

The bundled project is `boqsucwgrskzaegnalss` (`https://boqsucwgrskzaegnalss.supabase.co`). This guide changes only administrator configuration. Users install the normal Linux app; provider secrets and the Apple `.p8` key stay outside the app, Git and Dropbox.

**Current hosted state, inspected November 26, 2026:** `/auth/v1/settings` reports Google and Apple disabled, email enabled, and `disable_signup: false`. Verify those settings in the dashboard before changing them. The v0.4 app disables the Google and Apple buttons while their providers are unavailable. No provider setup or live user test has been performed yet.

## Supabase desktop redirect

The app binds `127.0.0.1` on a dynamically chosen port and listens only at `/auth/callback`. It passes `http://127.0.0.1:<port>/auth/callback?state=<random>` as `redirect_to`. Add this **additional redirect URL** in Authentication → URL Configuration:

```text
http://127.0.0.1:*/auth/callback?state=*
```

Supabase's documented `*` wildcard matches non-separator characters, so it can cover the port and nonce while the host and callback path stay fixed. Before release, verify this exact pattern against the hosted project with a real test sign-in. If the dashboard rejects the pattern or a real callback, use a fixed free port and an exact redirect URL, update the app, and re-test. Do not use `http://localhost` as a substitute: the listener binds `127.0.0.1` only. The app checks the random state, path and PKCE exchange before accepting the callback.

The **provider-to-Supabase callback** is different and always HTTPS:

```text
https://boqsucwgrskzaegnalss.supabase.co/auth/v1/callback
```

Register this HTTPS callback with Google and Apple. Do **not** register the desktop loopback URL with them.

## Google first

1. In Google Cloud, create or select the Shalinx project. Configure Google Auth Platform branding and an **External** audience in **Testing**, adding only designated test accounts. Request basic OpenID identity scopes (`openid`, `email`, `profile`); no Google data API scopes are needed.
2. Create a **Web application** OAuth client because Supabase brokers the provider sign-in. Enter the exact authorized redirect URI displayed by Supabase's Google provider page; it should be the HTTPS URL above. Follow Google's current domain, origin and branding instructions shown for your setup. Do not enter the desktop loopback as a Google redirect.
3. In Supabase Authentication → Providers → Google, enter the client ID and client secret and enable Google. Keep them out of the desktop app. Add the desktop redirect pattern above to Authentication → URL Configuration.
4. Test with a fresh Google test account and then with an existing verified same-email account. Record the Supabase user UUID before and after. Test on both `ljubljana` and `basel`, including restart, history, sync and quota. Google Testing audience restrictions remain until you intentionally publish the consent screen. Public use may require Google verification, a website, privacy policy and other branding requirements; check Google's current review process before launch.

## Apple after Google works

1. In Apple Developer, enable Sign in with Apple on the existing App ID `com.buturovic.shalinx`. Create a separate Services ID for browser sign-in, proposed `com.buturovic.shalinx.web` (check availability), and associate it with the App ID.
2. Configure the web domain `boqsucwgrskzaegnalss.supabase.co` and return URL `https://boqsucwgrskzaegnalss.supabase.co/auth/v1/callback`. Confirm the values on Supabase's Apple provider page and meet Apple's website/domain verification requirements.
3. Create the Sign in with Apple key, retain its `.p8` securely outside Git and Dropbox, and record the Team ID and Key ID. Generate the Apple client-secret JWT with a trusted local method and place the Services ID and secret in the Supabase Apple provider settings. Never put them in the client or logs. Rotate the secret before its maximum six-month expiry; set a reminder around month five. If a native iOS client is added later, keep the Services ID first in Supabase's client ID list and add the native bundle ID separately.
4. Enable Apple only for a controlled test. Test Linux browser login, restart, same-user identity linking, and Hide My Email. A relay address may not match an existing email account. Link the provider while signed into the original account before trying standalone Apple sign-in. Verify that history and quota remain under the original UUID.

## Signup and abuse review

Enabling new-user signup applies to more than the GUI. Hiding a signup button does not prevent direct email signup through Supabase Auth. The current public settings endpoint reports signup enabled and email authentication enabled. Verify whether disabling email signup separately is possible in your project without breaking existing email/password login; test that before any change. Existing backend caps (30 attempts per user per month, 2 per rolling minute, 2,000 globally per month) and the administrative pause switch remain in force, but public signup can create many accounts. Review Supabase Auth rate limits, CAPTCHA/bot protection, email sending and project usage limits before public registration. No recognition call occurs on signup or login.

Manual identity linking must be enabled in Supabase Authentication configuration for **Link Google/Apple** to work. An identity already attached to another Supabase user cannot be merged by the app. Keep the original account, investigate the conflict in the dashboard, and do not reassign history automatically.

## Administrator acceptance and release gate

The app's browser callback and exchange have local automated tests. The hosted redirect allowlist, provider setup, signup behavior, automatic same-email linking and Apple relay-email behavior require real tests before claiming public readiness. Confirm that a new user sees empty history, two machines share a single UUID and quota, explicit linking preserves UUID, and another account cannot read or upload the first account's rows. A canceled sign-in must leave the original account signed in. Only with explicit approval perform a minimal paid hosted-recognition test. Obtain approval before changing live settings, enabling broad registration, backend deployment or PyPI publication.

Official references: [Supabase redirect URLs](https://supabase.com/docs/guides/auth/redirect-urls), [Google setup](https://supabase.com/docs/guides/auth/social-sign-in/auth-google), [Apple setup](https://supabase.com/docs/guides/auth/social-sign-in/auth-apple), [identity linking](https://supabase.com/docs/guides/auth/auth-identity-linking), [Google OAuth web server](https://developers.google.com/identity/protocols/oauth2/web-server).
