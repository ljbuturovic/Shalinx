# Shalinx v0.2 — Cloud synchronization

Shalinx v0.1 is a functioning Python/PySide6 Linux desktop music recognition application, distributed on PyPI and tested on two Linux computers (ljubljana and basel). It captures desktop audio with FFmpeg, recognizes songs using AudD, and stores recognition history in SQLite.

Implement optional cross-device synchronization using Supabase. The immediate acceptance test is that a song recognized on ljubljana appears on basel when both are signed into the same Shalinx account. The future iOS application will use the same backend and data model.

## 1. Inspect the existing implementation

- Inspect the current code, SQLite schema, application settings, and tests before making changes.
- Preserve existing functionality and local recognition history. Make migrations backward-compatible and non-destructive.
- Retain SQLite as the local store; synchronization must be optional. The app must still recognize songs using AudD and save them locally if Supabase is unavailable, assuming AudD itself is reachable.

## 2. Supabase configuration and schema

- Use the official Python Supabase client where practical.
- Use `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` for development configuration. Document how to configure them; never embed a database password, secret key, or service-role key in the app.
- Create a version-controlled SQL migration defining a recognition history table based on the existing local schema. Use UUIDs for globally unique recognition event IDs, an authenticated owner UUID, UTC recognition timestamps, and appropriate metadata fields (including the existing raw recognition response if appropriate). Document the resulting schema for the future iOS client.
- Enable RLS and explicitly grant only the required table privileges to the authenticated role. Do not grant access to anonymous users. Policies must enforce `auth.uid() = user_id` for reads and writes, including write checks. Avoid granting update/delete privileges unless a supported feature needs them.
- Do not assume automatic API grants are enabled. Provide SQL for manual execution in the Supabase SQL Editor; do not execute it against the remote project without explicit approval.

## 3. Authentication

- Add a simple sign-in interface using Supabase email/password authentication, plus sign-out and a visible signed-in account/sync status.
- Public registration and social login are out of scope. The first test user will be created manually in the Supabase dashboard.
- Keep access and refresh tokens secure; use an OS credential store if available, or fall back to requiring sign-in again. Do not persist passwords or session tokens in plaintext or log them.
- Do not synchronize the AudD API token or audio recordings. AudD remains independently configured on each device.

## 4. Synchronization

- Assign stable UUIDs to local recognition events, including existing records during migration. Preserve them across retries and downloads; do not deduplicate by song title because repeated recognitions can be legitimate distinct events.
- On first sign-in, ask whether to upload the existing unassociated local recognition history to the signed-in account. Never silently upload another account's history. Keep local data partitioned or otherwise isolated by account; signing out or switching accounts must not reveal or upload another user's history.
- Store pending uploads durably in SQLite. Make retries idempotent using the recognition UUID and the authenticated owner's identity; handle transient errors gracefully without creating duplicate cloud rows.
- Synchronize at sign-in/startup, after successful recognition, on manual refresh, and periodically while signed in (a modest polling interval, e.g. 30 seconds, is sufficient for v0.2). Implement cloud reads with pagination so large histories are not silently truncated.
- Merge downloaded events into local history without creating duplicate rows. Order history by UTC recognition timestamp, newest first.
- Preserve local operation during network failures; show useful sync status and retry later. Keep all network work off the GUI thread.
- If existing history deletion features would conflict with append-only sync, handle them explicitly; do not silently resurrect deleted records. Full cross-device editing/deletion is out of scope unless necessary to preserve existing behavior.

## 5. Tests and documentation

- Add automated tests without consuming paid AudD requests or requiring a live Supabase instance. Test migration, stable IDs, idempotent synchronization, offline retries, and account isolation using mocks or local fixtures as appropriate.
- Provide a manual integration test plan for two machines and two distinct test accounts, including verifying that account A cannot read or write account B's history through the API.
- Run the existing and new tests. Update README with setup, SQL migration steps, configuration, sign-in, and synchronization behavior.
- Report any limitations or unresolved security issues explicitly. Do not publish a new PyPI version automatically.

## Out of scope

iOS GUI, Google/Apple login, public registration, music purchasing, monetization, centralized AudD billing, and album artwork storage. No major GUI redesign.

Prioritize simplicity and reliability. The target is a small, maintainable extension of the existing working application, not a new application or a general-purpose sync framework.
