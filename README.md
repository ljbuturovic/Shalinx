# Shalinx

Shalinx identifies music playing through your Linux desktop output. It records ten seconds from the default output monitor, asks AudD to identify the song, and saves successful matches in SQLite. Optional Supabase sign-in synchronizes history between devices.

## Requirements

- Linux with PipeWire's PulseAudio compatibility or PulseAudio
- `ffmpeg` and `pactl` available on `PATH`
- Python 3.10 or newer and `pipx`
- An AudD API token
- Optional: a Supabase project for cross-device history

## Install and launch

Install from PyPI after a release is published:

```bash
pipx install shalinx
export AUDD_API_TOKEN='your-token-here'
shalinx
```

To install directly from a local checkout instead:

```bash
cd ~/github/Shalinx
pipx install .
```

If `shalinx` is not found after installation, run `pipx ensurepath` and start a new shell. The `AUDD_API_TOKEN` environment variable must be available when you launch the app.

The current PyPI release may be older than this v0.2 source checkout. To test the new sync code without publishing, install this checkout in an isolated environment with `pipx install .` (or `uv pip install -e .` inside a `uv` environment).

Play a song through the computer's default audio output, then click **Identify song**. The app records the output monitor, not the microphone. It opens song links with your default browser. Click the trash icon beside a history entry to remove it after confirmation.

History rows show cover thumbnails from AudD's song links when available, including for previously saved matches. Artwork loads in the background and is cached under `${XDG_CACHE_HOME:-~/.cache}/shalinx/artwork`.

History is stored in `${XDG_DATA_HOME:-~/.local/share}/shalinx/history.sqlite3`. The AudD token is read from the environment and is never stored in the database. The database does store AudD's full response metadata for successful matches.

## Optional Supabase sync

1. Create a Supabase project. In its dashboard, manually add the first test user under **Authentication → Users**. The application has no sign-up screen.
2. Run [`supabase/migrations/20261126_recognitions.sql`](supabase/migrations/20261126_recognitions.sql) once in the project's SQL Editor. This creates `public.recognitions`, enables RLS, revokes anonymous table access, and grants authenticated clients only `SELECT` and `INSERT`. Do not run the migration with the desktop app.
3. Configure each machine's shell before starting Shalinx:

   ```bash
   export SUPABASE_URL='https://your-project.supabase.co'
   export SUPABASE_PUBLISHABLE_KEY='your-publishable-key'
   export AUDD_API_TOKEN='your-own-AudD-token'
   shalinx
   ```

Use the **Sign in** button with the manually created user's email and password. The account label shows which history is visible. **Refresh** syncs immediately; the app also syncs after recognition and every 30 seconds while signed in. Network errors leave local recognitions and pending uploads intact for retry.

On the first sign-in with older unassociated local history, Shalinx asks whether to assign and upload it to that account. Declining keeps it local and hidden while signed in; **Upload local history** allows a later choice. Signed-out history and each account's history are separate local views. Deleting a signed-in row hides it on that device and prevents local resurrection, but the cloud copy remains visible on other devices. There is no cloud delete policy in v0.2.

The app stores access and refresh tokens only through the Linux OS Secret Service credential store when it is available. Otherwise it keeps the session in memory and asks for sign-in again after restart. It never stores passwords, Supabase tokens, AudD tokens, or audio recordings in SQLite.

### Cloud schema for a future iOS client

`public.recognitions` is an append-only event table: `id` is a stable UUID per recognition, `user_id` is the Supabase Auth owner UUID, and `recognized_at` is a UTC `timestamptz`. Title, artist, album, release date, song link, and raw AudD response (`metadata` JSONB) travel with the event. Repeated recognitions of the same song have different IDs. iOS clients should use the publishable key with the signed-in user's JWT; RLS allows only that user's reads and inserts. Audio, artwork files, and the AudD token are not synchronized.

See the [two-machine integration test](docs/sync-integration-test.md) for account and RLS checks. Local SQLite history is not encrypted; account separation in the desktop app does not prevent someone with access to your Linux user files from opening the database directly. A deleted signed-in row remains in the cloud and on other devices in v0.2. Each refresh scans all cloud history pages, which may become slow for very large accounts. Supabase access tokens may remain valid until their normal expiry after sign-out; the refresh token is revoked for this device when Supabase is reachable.

## Development and offline tests

```bash
uv venv .venv --python 3.12 --prompt shalinx
uv pip install --python .venv/bin/python -e .
.venv/bin/python -m unittest discover -s tests -v
```

These tests do not call AudD or use an API token.
