# Shalinx

This is source code repo for "Shalinx". Shalinx is a Linux and iPhone
song recognition app. Context: iPhone users have access to Shazam app
that recognizes songs. However the app is not available for
Linux. Therefore Linux desktop users cannot see their Shazam list on their desktops. 

There are also good song recognition apps for Linux, such as SongRec
and Mousai, but they are not available for iPhone.

Hence Shalinx: a Linux and iPhone song recognition app. After you
recognize songs on iPhone using Shalinx, you can open Shalinx on Linux
desktop and all the songs are automatically there (assuming you use
the same Shalinx account on both devices). It works the other way too:
songs recognized on Linux are automatically visible in the Shalinx
iPhone app.

By default, when you tap **Identify song**, Shalinx records a ten-second
sample from the Linux computer's audio output or the iPhone's microphone. It sends
the sample to an authenticated Supabase Edge Function, which asks AudD
to identify the song. Successful matches are saved to your account in
Supabase and appear on both devices when you sign in with the same
account. For faster loading and access during network interruptions,
the Linux app also keeps a local SQLite copy of your history.
The server controls hosted recognition availability and usage limits.

## Requirements

- Linux with PipeWire's PulseAudio compatibility or PulseAudio
- `ffmpeg` and `pactl` available on `PATH`
- Python 3.11 or newer and `pipx` (`pipx` installs Shalinx's Python package dependencies)

## Install and launch

Install from PyPI after a release is published:

```bash
pipx install shalinx
shalinx
```

To install directly from a local checkout instead:

```bash
cd ~/github/Shalinx
pipx install --force .
```

If `shalinx` is not found after installation, run `pipx ensurepath` and start a new shell. Use **Sign in** to create an account with Apple or Google, or sign in with administrator-provided email/password credentials; no AudD token is needed on your computer.

The packaged version in this checkout is v0.6.2. To test source changes before a new PyPI release, run `uv run shalinx` from this checkout, or install it in an isolated environment with `pipx install --force .`.

Play a song through the computer's default audio output, then click **Identify song**. The app records the output monitor, not the microphone. The compact history table fills most of the window; click a column header to sort, including chronological sorting by **Release date**. Double-click a song to open its link in your default browser, or click its trash icon to remove it after confirmation. The Linux window uses the Shalinx iPhone icon beside its title and shows the latest result only after a recognition.

History rows show cover thumbnails from AudD's song links when available, including for previously saved matches. Artwork loads in the background and is cached under `${XDG_CACHE_HOME:-~/.cache}/shalinx/artwork`.

History is stored in `${XDG_DATA_HOME:-~/.local/share}/shalinx/history.sqlite3`. The database stores the server's sanitized recognition metadata for successful hosted matches. Audio and tokens are never stored in SQLite.

## Recognition routes

There are two song recognition routes: **hosted** and **direct**. The
Linux client defaults to the hosted route: it sends audio to the
authenticated Supabase Edge Function, which enforces account and usage
limits before calling AudD. The AudD credential stays in the Edge
Function secret store. This route requires sign-in; its current
allowance is up to 30 attempts per user per month, subject to the
server's pause switch, rate limit and global cap. Availability and
limits may change. The app never retries an uncertain provider request
automatically. The status bar shows the server-reported personal
monthly allowance remaining after a response, along with
synchronization status. A signed-out user can still view unassociated
local history.

The optional direct route lets a developer run the Linux client with
their own AudD credential, independently of the hosted recognition
endpoint and its quotas. Set `SHALINX_RECOGNITION_MODE=direct` and
`AUDD_API_TOKEN` to send audio straight to AudD under that credential
and its billing. The app never switches to direct mode automatically.

The iPhone client supports only the hosted route.

The public Supabase URL and publishable key are bundled in the
client. On Linux, developers can override them with `SUPABASE_URL` and
`SUPABASE_PUBLISHABLE_KEY`.

To configure a new Shalinx deployment, the administrator must first
run the [v0.3 SQL
migration](supabase/migrations/20261126_hosted_recognition.sql), add
the AudD Edge Function secret, deploy the function, test the
safeguards, and then enable recognition. 

## Optional Supabase sync

1. Use the existing Supabase project. Google and Apple sign-in are configured and have been tested with existing accounts on iPhone; a different Supabase project needs its own provider configuration.
2. Run [`supabase/migrations/20261126_recognitions.sql`](supabase/migrations/20261126_recognitions.sql) once in the project's SQL Editor. This creates `public.recognitions`, enables RLS, revokes anonymous table access, and grants authenticated clients only `SELECT` and `INSERT`. Do not run the migration with the desktop app.
3. The bundled public project values work for the Shalinx project. For a different project, override them before starting Shalinx:

   ```bash
   export SUPABASE_URL='https://your-project.supabase.co'
   export SUPABASE_PUBLISHABLE_KEY='your-publishable-key'
   shalinx
   ```

Click **Sign in** and choose Apple or Google under **Sign in or create an account.** A new account is created automatically on first sign-in with either provider. The same flow signs in returning users. Provider sign-in opens your default browser and returns to Shalinx; unavailable providers are labeled in the menu. **Sign in with provided credentials.** is a separate section for users who have been issued an email and password by the Shalinx administrator. There is no email/password registration in the app. Clicking **Identify song** while signed out opens the same sign-in choices. While signed in, **Account → Linked identities** shows sign-in methods using Supabase identity data and offers linking where available. The separate **Sign out** button hides that account's local history. **Account → Refresh history** syncs immediately; the app also syncs after recognition and every 60 seconds while signed in. Network errors leave local recognitions and pending uploads intact for retry.

On the first sign-in with older unassociated local history, Shalinx asks whether to assign and upload it to that account. Declining keeps it local and hidden while signed in; **Account → Upload local history** allows a later choice when local history is available. Signed-out history and each account's history are separate local views. After the [recognition deletion migration](supabase/migrations/20261127_recognition_delete.sql) is applied, deleting a signed-in row removes its cloud copy on the next sync, including rows previously hidden on Linux. Deletions made while offline retry later. Signed-out rows remain local-only.

The app stores Supabase access and refresh tokens in Linux Secret Service when available. Otherwise it uses a private `0600` file in `~/.local/state/shalinx` (or `XDG_STATE_HOME/shalinx`) inside a `0700` directory. This fallback protects against other local users but is not encrypted against someone with access to your Linux account. It never stores passwords, provider tokens, AudD tokens or audio recordings in SQLite.

### Account deletion (v0.6)

**Account → Delete account** requests a fresh linked sign-in and explicit confirmation. Once the server confirms deletion, Shalinx removes that account's local history and saved credentials; other connected devices remove their copies on their next online account check. Anonymous local history and other accounts' rows remain. Offline devices cannot be wiped instantly. If the server cannot confirm completion, retry from Account settings or contact support; recognition is blocked while deletion is pending. This action is distinct from deleting one song or signing out. The account-deletion endpoint and migration are deployed to production.

The five v0.6 migrations and both Edge Functions passed hosted disposable-account validation in Shalinx-Staging and are deployed to production. The public [Privacy Policy](https://ljbuturovic.github.io/Shalinx/privacy/), [Terms of Use](https://ljbuturovic.github.io/Shalinx/terms/), and [Support page](https://ljbuturovic.github.io/Shalinx/) are built into both clients. Linux can override them with `SHALINX_PRIVACY_URL`, `SHALINX_TERMS_URL`, and `SHALINX_SUPPORT_URL`. Hosted recognition requires an account-level confirmation of age 16+, Terms acceptance and Privacy acknowledgment once the administrator enables the server gate. The current policy version is `2026-11-27`; a later version requires a new confirmation. The gate is off during rollout so older clients keep working until updated clients are available.

### Cloud schema shared with iPhone

`public.recognitions` is an event table: `id` is a stable UUID per recognition, `user_id` is the Supabase Auth owner UUID, and `recognized_at` is a UTC `timestamptz`. Title, artist, album, release date, song link, and recognition metadata (`metadata` JSONB) travel with the event. Older direct recognitions may contain the full AudD response; hosted v0.3 recognitions contain sanitized result fields. Repeated recognitions of the same song have different IDs. The iPhone client uses the publishable key with the signed-in user's JWT; RLS allows only that user's reads, inserts, and, after the deletion migration, deletes. Audio, artwork files, and the AudD token are not synchronized.

## iPhone app (v0.6)

The [iPhone app](mobile/README.md) lives in `mobile/` and uses the same Supabase account, recognition endpoint and history as Linux. Apple and Google sign-in, live song recognition, two-way history sync, and deletion across devices have worked on a physical iPhone. Recognition records ten seconds from the iPhone microphone. Music played through the same iPhone speaker can continue during recording; headphones and Bluetooth output are not captured by that microphone. History shows cover art when the song link supplies it and a music-note placeholder otherwise.

Production-mode iPhone builds run without an Expo development server. See the [iPhone setup and build instructions](mobile/README.md). The **Test microphone WAV (no upload)** button appears only in development builds; successful live recognitions have already validated the complete path.

See the [two-machine integration test](docs/sync-integration-test.md) for account and RLS checks. Local SQLite history is not encrypted; account separation in the desktop app does not prevent someone with access to your Linux user files from opening the database directly. Each refresh scans all cloud history pages, which may become slow for very large accounts. Supabase access tokens may remain valid until their normal expiry after sign-out; the refresh token is revoked for this device when Supabase is reachable.

The source contains the [account deletion](supabase/migrations/20261128_account_deletion.sql) and [policy acceptance and usage cleanup](supabase/migrations/20261129_policy_acceptance_usage_cleanup.sql) migrations. Ordinary users do not need to configure AudD or Supabase secrets.

## Development and offline tests

```bash
uv venv .venv --python 3.12 --prompt shalinx
uv pip install --python .venv/bin/python -e .
.venv/bin/python -m unittest discover -s tests -v
```

These tests do not call AudD or use an API token.

## License

Shalinx's original code and documentation are licensed under the [MIT License](LICENSE). Copyright (c) 2026 Ljubomir Buturovic. Third-party dependencies retain their own licenses and notices. Song metadata, linked album artwork, and external services remain subject to their providers' terms; the Shalinx license does not change those rights or obligations.
