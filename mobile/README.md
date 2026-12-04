# Shalinx iPhone v0.6.0 release-candidate source

This Expo SDK 57 / React Native / TypeScript app uses the Shalinx Supabase backend. The production URL and publishable key remain the defaults.

## Develop on Linux

Use Node 20.19 or newer, npm, an Expo account with EAS access, Apple Developer membership, and a real iPhone. The existing App ID and App Store Connect record must be verified before building. No Mac is needed for an EAS cloud build.

```bash
cd ~/github/Shalinx/mobile
npm ci
npm run typecheck
npm run lint
npm test
npm run expo-check
npx expo config --type public
```

The app uses `com.buturovic.shalinx`, scheme `shalinx`, and Google redirect `shalinx://auth/callback`. The Supabase URL and publishable key are public client identifiers. There is no AudD or service-role secret in this project.

## Sign-in and account creation

Under **Sign in or create an account.**, choose Apple or Google. A new account is created automatically on first sign-in with either provider; returning users use the same buttons. **Sign in with provided credentials.** is a separate section for users who have been issued an email and password by the Shalinx administrator. The app does not offer email/password registration. Account settings retain **Delete account**, which requires fresh verification with a linked sign-in method.

The EAS project is linked as `@ljubomir/shalinx` (project ID `6a9a88f8-834a-4c03-b67a-0051f5e6239a`). Production-mode [iOS 0.6.0 build 7](https://expo.dev/accounts/ljubomir/projects/shalinx/builds/18816fda-766c-435d-a5a3-9b1305c74887) finished successfully and is ready for TestFlight upload; it has not been submitted to App Store Connect. A physical iPhone is registered under Apple Team `KUUW394LCN`. The [latest development build](https://expo.dev/accounts/ljubomir/projects/shalinx/builds/227ebf9b-85f8-434a-b736-76d9e9aa2d1a) finished on 2026-11-27 for `com.buturovic.shalinx` (v0.5.0, build number 2). It includes the Home Screen icon and a native audio session patch that has been tested while music plays through the same iPhone speaker. For a later development rebuild, run:

```bash
cd ~/github/Shalinx/mobile
eas build --platform ios --profile development
```

Confirm the existing Apple Team `KUUW394LCN`, bundle ID `com.buturovic.shalinx`, and registered iPhone when prompted. Select the existing App ID if offered; do not create a replacement identifier or App Store Connect record. Open the build page on that iPhone and tap **Install**. Enable iOS Developer Mode if prompted. Start the JavaScript server with:

```bash
cd ~/github/Shalinx/mobile
npx expo start --dev-client
```

The iPhone and computer must be able to reach the development server; use Expo's tunnel option if local networking prevents that. `eas build --platform ios --profile internal` creates a standalone internal build after device validation.

### Use the staging backend on a physical iPhone

Obtain the **publishable** key for Shalinx-Staging (`gmtpvsownvzssrpymmuu`) from its Supabase API Keys page. Enter it through a silent prompt, then start Metro with both overrides:

```bash
cd ~/github/Shalinx/mobile
read -rs -p 'Staging publishable key: ' STAGING_PUBLISHABLE_KEY; echo
EXPO_PUBLIC_SHALINX_SUPABASE_URL=https://gmtpvsownvzssrpymmuu.supabase.co \
EXPO_PUBLIC_SHALINX_SUPABASE_PUBLISHABLE_KEY="$STAGING_PUBLISHABLE_KEY" \
EXPO_PUBLIC_SHALINX_DISABLE_RECOGNITION=1 \
npx expo start --dev-client --clear
unset STAGING_PUBLISHABLE_KEY
```

Connect the installed development build to this Metro server. The overrides affect JavaScript only, so the existing development build can be used. The Supabase URL scopes the saved session, separating staging and production credentials. Both Supabase overrides must be supplied together; removing them restores production defaults. A Supabase URL override also pauses Identify locally by default. An explicitly approved recognition test on another backend can opt in with `EXPO_PUBLIC_SHALINX_ENABLE_RECOGNITION=1`; `EXPO_PUBLIC_SHALINX_DISABLE_RECOGNITION=1` always takes priority.

## Safe audio preflight

The development build has **Test microphone WAV (no upload)** as an optional diagnostic. It passed on a real iPhone, and live recognition has also worked. The test never calls the Edge Function. The app captures PCM in memory through `expo-audio`, downmixes/resamples to signed little-endian 16-bit, 44,100 Hz mono, builds a RIFF/WAVE container and validates it against the same checks as the deployed function. It does not create a temporary audio file. During `npm ci`, the `postinstall` script patches `expo-audio`'s native iOS stream to use a mixing `playAndRecord` session; its stock record-only session interrupts music playing on the same phone. This patch requires a new native development build; a JavaScript reload cannot apply it. Same-phone speaker playback has been tested. Build 5 requests the Bluetooth A2DP output route while recording; car playback volume and recognition were confirmed on a physical iPhone before preparing the production build.

With explicit approval for a billable recognition, sign in, tap **Identify song**, and check one result in Linux after its automatic refresh. Then recognize a different song on Linux and pull down on iPhone history. Confirm both clients report the same account UUID and share the monthly allowance. Repeat sign-in with Apple, Google and an existing email/password account separately. Test a second account for empty/private history and sign-out isolation. Test cancellation, microphone denial, offline mode, no match and quota/pause responses. The app makes no automatic retry of uncertain recognition calls.

History is cloud-first, in stable reverse-chronological pages. A match whose history insert fails is held in account-scoped SecureStore storage for retry; sign-out warns before discarding unsynced matches. Session data is chunked across SecureStore values to avoid per-value size limits. No audio is persisted. The trash icon deletes one recognition after confirmation. Pending deletions are held privately for retry and sync with Linux after the [deletion migration](../supabase/migrations/20261127_recognition_delete.sql) is applied.

Account settings contain a separate **Delete account** action with cross-device warning, confirmation and a fresh linked sign-in. Successful server-confirmed deletion clears this account's pending recognitions, pending song deletions and saved session. An offline second device clears its own account cache when it next verifies online. The v0.6 migrations and Edge Functions are deployed to production.

The app defaults to the permanent [Privacy Policy](https://ljbuturovic.github.io/Shalinx/privacy/), [Terms of Use](https://ljbuturovic.github.io/Shalinx/terms/) and [Support](https://ljbuturovic.github.io/Shalinx/) pages. `EXPO_PUBLIC_SHALINX_PRIVACY_URL`, `EXPO_PUBLIC_SHALINX_TERMS_URL`, and `EXPO_PUBLIC_SHALINX_SUPPORT_URL` can override these for a controlled test build. The first-use screen explains the short microphone sample and AudD processing. After sign-in, users confirm age 16+, accept the Terms and acknowledge Privacy once per policy version; the record is stored in Supabase for both devices. The server-side recognition gate defaults to off until updated clients have rolled out.

## Public-release work still required

Before an external App Store release, confirm the Google production audience, final privacy questionnaire, export compliance, and App Store review requirements. The signed production-mode build above can be uploaded for TestFlight testing and later selected for App Store submission.
