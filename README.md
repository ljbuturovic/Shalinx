# Shalinx

Shalinx identifies music playing through your Linux desktop output. It records ten seconds from the default output monitor, sends the recording to an authenticated Supabase Edge Function for recognition, and saves successful matches in SQLite. Supabase sign-in synchronizes history between devices. Hosted recognition is paused until the project administrator deploys and enables it.

## Requirements

- Linux with PipeWire's PulseAudio compatibility or PulseAudio
- `ffmpeg` and `pactl` available on `PATH`
- Python 3.10 or newer and `pipx`
- A Shalinx account created by the project administrator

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

If `shalinx` is not found after installation, run `pipx ensurepath` and start a new shell. Sign in with your Shalinx account to identify songs using hosted recognition; no AudD token is needed on your computer.

The current PyPI release may be older than this v0.3 source checkout. To test the new code without publishing, install this checkout in an isolated environment with `pipx install --force .` (or `uv pip install -e .` inside a `uv` environment).

Play a song through the computer's default audio output, then click **Identify song**. The app records the output monitor, not the microphone. It opens song links with your default browser. Click the trash icon beside a history entry to remove it after confirmation.

History rows show cover thumbnails from AudD's song links when available, including for previously saved matches. Artwork loads in the background and is cached under `${XDG_CACHE_HOME:-~/.cache}/shalinx/artwork`.

History is stored in `${XDG_DATA_HOME:-~/.local/share}/shalinx/history.sqlite3`. The database stores the server's sanitized recognition metadata for successful hosted matches. Audio and tokens are never stored in SQLite.

## Hosted recognition (v0.3)

Hosted recognition is the default. Sign in, play music, and click **Identify song**. The administrator's AudD credential stays in the Edge Function secret store; each request is subject to the server's pause switch and per-user and global quotas. The app never retries an uncertain paid request automatically. It shows the server-reported personal monthly allowance remaining after a response. A signed-out user can still view unassociated local history, but must sign in to use hosted recognition.

The public Supabase URL and publishable key are bundled in v0.3. Developers can override them with `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY`. For explicit direct recognition with your **own** AudD credential and billing, set `SHALINX_RECOGNITION_MODE=direct` and `AUDD_API_TOKEN`; the app never silently switches to direct mode.

The administrator must first run the [v0.3 SQL migration](supabase/migrations/20261126_hosted_recognition.sql), add the AudD Edge Function secret, deploy the function, test the safeguards, and then enable recognition. See the [deployment guide and HTTP contract](docs/hosted-recognition.md). None of these server operations happen during client installation.

## Optional Supabase sync

1. Create a Supabase project. In its dashboard, manually add the first test user under **Authentication → Users**. The application has no sign-up screen.
2. Run [`supabase/migrations/20261126_recognitions.sql`](supabase/migrations/20261126_recognitions.sql) once in the project's SQL Editor. This creates `public.recognitions`, enables RLS, revokes anonymous table access, and grants authenticated clients only `SELECT` and `INSERT`. Do not run the migration with the desktop app.
3. The bundled public project values work for the Shalinx project. For a different project, override them before starting Shalinx:

   ```bash
   export SUPABASE_URL='https://your-project.supabase.co'
   export SUPABASE_PUBLISHABLE_KEY='your-publishable-key'
   shalinx
   ```

Use the **Sign in** button with the manually created user's email and password. The account label shows which history is visible. **Refresh** syncs immediately; the app also syncs after recognition and every 60 seconds while signed in. Network errors leave local recognitions and pending uploads intact for retry.

On the first sign-in with older unassociated local history, Shalinx asks whether to assign and upload it to that account. Declining keeps it local and hidden while signed in; **Upload local history** allows a later choice. Signed-out history and each account's history are separate local views. Deleting a signed-in row hides it on that device and prevents local resurrection, but the cloud copy remains visible on other devices. There is no cloud delete policy in v0.2.

The app stores access and refresh tokens only through the Linux OS Secret Service credential store when it is available. Otherwise it keeps the session in memory and asks for sign-in again after restart. It never stores passwords, Supabase tokens, AudD tokens, or audio recordings in SQLite.

### Cloud schema for a future iOS client

`public.recognitions` is an append-only event table: `id` is a stable UUID per recognition, `user_id` is the Supabase Auth owner UUID, and `recognized_at` is a UTC `timestamptz`. Title, artist, album, release date, song link, and recognition metadata (`metadata` JSONB) travel with the event. Older direct recognitions may contain the full AudD response; hosted v0.3 recognitions contain sanitized result fields. Repeated recognitions of the same song have different IDs. iOS clients should use the publishable key with the signed-in user's JWT; RLS allows only that user's reads and inserts. Audio, artwork files, and the AudD token are not synchronized.

See the [two-machine integration test](docs/sync-integration-test.md) for account and RLS checks. Local SQLite history is not encrypted; account separation in the desktop app does not prevent someone with access to your Linux user files from opening the database directly. A deleted signed-in row remains in the cloud and on other devices in v0.2. Each refresh scans all cloud history pages, which may become slow for very large accounts. Supabase access tokens may remain valid until their normal expiry after sign-out; the refresh token is revoked for this device when Supabase is reachable.

## Development and offline tests

```bash
uv venv .venv --python 3.12 --prompt shalinx
uv pip install --python .venv/bin/python -e .
.venv/bin/python -m unittest discover -s tests -v
```

These tests do not call AudD or use an API token.
