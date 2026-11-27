# Shalinx iPhone internal MVP (v0.5)

This Expo SDK 56 / React Native / TypeScript app uses the existing Shalinx Supabase project, account UUIDs, `public.recognitions` table and `recognize` Edge Function. It is an internal test build. No public App Store submission or hosted configuration has been performed.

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

See [the administrator setup guide](ADMIN-SETUP.md) before any auth test. The app uses `com.buturovic.shalinx`, scheme `shalinx`, and Google redirect `shalinx://auth/callback`. The Supabase URL and publishable key are public client identifiers. There is no AudD or service-role secret in this project.

The EAS project is linked as `@ljubomir/shalinx` (project ID `6a9a88f8-834a-4c03-b67a-0051f5e6239a`). A physical iPhone is registered under Apple Team `KUUW394LCN`. The [latest development build](https://expo.dev/accounts/ljubomir/projects/shalinx/builds/227ebf9b-85f8-434a-b736-76d9e9aa2d1a) finished on 2026-11-27 for `com.buturovic.shalinx` (v0.5.0, build number 2). It includes the new Home Screen icon and a native audio session patch that has been tested while music plays through the same iPhone speaker. For a later development rebuild, run:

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

## Safe audio preflight

The development build has **Test microphone WAV (no upload)** as an optional diagnostic. It passed on a real iPhone, and live recognition has also worked. The test never calls the Edge Function. The app captures PCM in memory through `expo-audio`, downmixes/resamples to signed little-endian 16-bit, 44,100 Hz mono, builds a RIFF/WAVE container and validates it against the same checks as the deployed function. It does not create a temporary audio file. During `npm ci`, the `postinstall` script patches `expo-audio`'s native iOS stream to use a mixing `playAndRecord` session; its stock record-only session interrupts music playing on the same phone. This patch requires a new native development build; a JavaScript reload cannot apply it. Same-phone speaker playback has been tested with the patched build.

With explicit approval for a billable recognition, sign in, tap **Identify song**, and check one result in Linux after its automatic refresh. Then recognize a different song on Linux and pull down on iPhone history. Confirm both clients report the same account UUID and share the monthly allowance. Repeat sign-in with Apple, Google and an existing email/password account separately. Test a second account for empty/private history and sign-out isolation. Test cancellation, microphone denial, offline mode, no match and quota/pause responses. The app makes no automatic retry of uncertain recognition calls.

History is cloud-first, in stable reverse-chronological pages. A match whose history insert fails is held in account-scoped SecureStore storage for retry; sign-out warns before discarding unsynced matches. Session data is chunked across SecureStore values to avoid per-value size limits. No audio is persisted. The trash icon deletes one recognition after confirmation. Pending deletions are held privately for retry and sync with Linux after the [deletion migration](../supabase/migrations/20261127_recognition_delete.sql) is applied.

## Public-release work still required

Implement authenticated account deletion of `public.recognitions` and the auth user, Apple token revocation where required, safe retention of global budget accounting, a privacy policy that discloses microphone audio processing by the hosted service and AudD, and App Store review preparation. Verify new-user Apple/Google onboarding, App Store build/version numbers, and the release redirect URI. This internal build is not ready for external public App Store release.
