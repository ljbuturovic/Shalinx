# Hosted recognition v1: deployment and operation

This release prepares a server-controlled recognition path. It starts **paused**. The v0.2 history table and its RLS policies remain unchanged.

## Deploy, in order

1. In Supabase **Authentication → Settings / General Configuration**, turn **Allow new users to sign up** off. Keep anonymous sign-ins off. Create the initial users manually under **Authentication → Users**. Before public signup, add email verification, CAPTCHA or equivalent and signup rate limits; per-user quotas do not prevent account creation abuse.
2. Open [`../supabase/migrations/20261126_hosted_recognition.sql`](../supabase/migrations/20261126_hosted_recognition.sql) from the GitHub checkout. Paste and run it **once** in the project's SQL Editor. Do not rerun the v0.2 history migration. The new configuration row has `enabled=false`, user monthly limit 30, user rolling 60-second limit 2, and global UTC-month limit 2,000.
3. In **Edge Functions → Secrets**, add `AUDD_API_TOKEN` using the [dashboard secret form](https://supabase.com/docs/guides/functions/secrets). Prefer a dedicated AudD credential for Shalinx if your AudD account permits one. Do not paste the token into chat, a command line, a `.env` committed to Git, or a client app. Verify your AudD plan and ask AudD for a provider-side hard account cap if desired.
4. From `~/github/Shalinx`, install and authenticate the Supabase CLI, then deploy only `recognize`:

   ```bash
   supabase login
   supabase link --project-ref boqsucwgrskzaegnalss
   supabase functions deploy recognize --use-api
   ```

   The project ref is the first part of the bundled project URL; you can independently confirm it in **Project Settings → General** or with `supabase projects list`. Do **not** use `--no-verify-jwt`. `supabase/config.toml` explicitly keeps JWT verification on. Deploying the function does not enable upstream requests while the SQL pause switch is off.
5. Test missing and invalid bearer tokens: the endpoint must return HTTP 401. A publishable key on `apikey` is public configuration, never user authentication. The function keeps the [platform JWT check](https://supabase.com/docs/guides/functions/auth-headers) on and independently calls [Supabase Auth `getUser`](https://supabase.com/docs/reference/javascript/auth-getuser) with the bearer token. It derives the owner only from that verified response. This supports both legacy HS256 sessions and newer signing keys; the current [JWKS-only `@supabase/server` user mode](https://github.com/supabase/server/blob/main/docs/auth-modes.md) would reject legacy HS256 tokens. Confirm direct Data API access to the quota RPC and private tables is denied for `anon` and `authenticated`.
6. Run the [local backend tests](#local-tests) and the [manual live smoke test](#manual-live-smoke-test). Change the temporary limits **before** enabling, use only deliberate billable calls, and leave `enabled=false` if any check is incomplete. Then set the intended limits and enable recognition explicitly:

   ```sql
   update private.recognition_config
   set enabled = true,
       user_monthly_limit = 30,
       user_minute_limit = 2,
       global_monthly_limit = 2000
   where singleton = true;
   ```

No migration, secret, deployment, enable switch or paid call is performed by installing the desktop app.

## Manual live smoke test

Run this only after the deployment is reviewed and you intentionally accept a few AudD calls. Inspect current usage first; a real reservation is never erased to make a test pass.

1. Set `enabled=false`, `user_monthly_limit=2`, `user_minute_limit=2`, and `global_monthly_limit=3` in `private.recognition_config`. Confirm the values with the query below. Confirm both Linux clients use the v0.3 checkout and no `SHALINX_RECOGNITION_MODE=direct` override is set.
2. Use a missing bearer token and then a malformed bearer token to call the function with a valid small WAV. Both requests must return 401; `private.recognition_attempts` count must stay unchanged. A request with `apikey` alone must also fail. Do not paste tokens into chat or command history.
3. Enable recognition. Sign in as the same account on ljubljana and basel, with no local AudD token. Identify one song on ljubljana. Verify one new reservation and one history row. On basel, wait up to 60 seconds; the row should appear without Refresh.
4. Identify a second song on basel. Verify shared personal usage of two and see it appear on ljubljana without Refresh. A third attempt by this account must return the monthly allowance message and cause no new reservation or AudD call.
5. If a second manually created account is available, make one request with it and confirm the global count reaches three. Its next request must be blocked by the global limit. Inspect the usage query rather than deleting usage rows.
6. Pause recognition with `update private.recognition_config set enabled=false where singleton=true;`. A new request must report paused while sign-in, history and synchronization still work. Restore the intended limits only after reviewing results; leave paused if any check is incomplete.

No-match and upstream-error accounting, duplicate/concurrent calls and malformed audio are covered by local tests. A live no-match or induced upstream failure is optional because it could consume a paid reservation.

## HTTP contract (v1)

`POST {SUPABASE_URL}/functions/v1/recognize` with:

- `Authorization: Bearer <Supabase user access JWT>`
- `apikey: <Supabase publishable key>`
- `X-Shalinx-Request-Id: <client-generated UUID>`; reuse the UUID only when retrying the *same* action. A deliberate new attempt gets a new UUID.
- `Content-Type: audio/wav` and a raw RIFF/WAVE body, PCM 16-bit little-endian, mono, 44,100 Hz, 2–12 seconds, at most 2 MiB. The Linux app records roughly 10 seconds. The server checks bytes and WAV structure before reserving quota.

Responses are JSON with `version: 1`, `request_id` and `code`. Successful recognition returns HTTP 200, `code: "match"`, a sanitized `result` containing `title`, `artist`, optional `album`, `release_date`, `song_link`, `label`, `timecode`, and `monthly_remaining`. No match returns HTTP 200 with `code: "no_match"` and `monthly_remaining`. Error codes: `invalid_request_id` (400), `invalid_audio` (400), `audio_too_large` (413), `unsupported_audio` (415), `duplicate` (409), `rate_limited` or `monthly_exhausted` (429), `paused`, `global_exhausted` or `unavailable` (503), and `upstream_failure` (502). Gateway or auth-layer invalid/expired tokens return HTTP 401. Errors never return the AudD token, audio or full upstream response.

A reservation is committed before the function calls AudD. Every attempted upstream call consumes one reservation even when AudD returns no match, errors, or times out. There is no automatic upstream retry or refund. A duplicate UUID for the same verified user returns 409 and never calls AudD again. A timeout after reservation may leave an uncertain outcome; start a new deliberate request only if you accept a second allowance charge. Disabling the pause switch blocks **new** reservations after the configuration update commits; already reserved or in-flight calls can finish.

## Limits and utilization

Use the Supabase SQL Editor as administrator. These tables have RLS and no client grants. A security-definer RPC is executable only by `service_role`, whose secret key remains inside the Edge Function environment. Only the Edge Function may reserve.

```sql
select enabled, user_monthly_limit, user_minute_limit, global_monthly_limit
from private.recognition_config;

-- Pause immediately for subsequent reservations:
update private.recognition_config set enabled = false where singleton = true;

-- Adjust any limit without a client release (zero means no calls):
update private.recognition_config set user_monthly_limit = 30,
  user_minute_limit = 2, global_monthly_limit = 2000 where singleton = true;

-- UTC calendar-month global usage:
select month_start, count(*) as reserved_requests
from private.recognition_attempts group by month_start order by month_start desc;

-- Per-user usage:
select user_id, month_start, count(*) as reserved_requests
from private.recognition_attempts
group by user_id, month_start order by month_start desc, reserved_requests desc;
```

Usage records contain only a verified user UUID, request UUID, reservation time and UTC month. They contain no audio or AudD response. Do not delete usage rows to make a test pass. The SQL cap is a **request-count cap**, not a guaranteed dollar cap or necessarily AudD's billing cycle. At $5 per 1,000, 2,000 requests are approximately $10 of request charges, but subscription minimums, other AudD consumers and actual plan terms can differ. [AudD lists current plans and says an account-level hard cap can be requested](https://audd.io/pricing/).

## Local tests

The JavaScript handler tests use a mocked AudD response and count actual upstream stub invocations:

```bash
node --test tests/recognize.test.mjs
```

The Python tests cover the client and existing SQLite/sync behavior:

```bash
~/github/uenv/ushalinx/.venv/bin/python -m pytest -q -p no:cacheprovider
```

For PostgreSQL concurrency and privilege checks, start a **disposable local Supabase** stack, apply both versioned migrations there, and create a `uv` test environment with `psycopg[binary]`. Set `PG_TEST_DSN` to that local Postgres URL, then run `tests/quota_postgres.py`. The script refuses non-loopback hosts and an already-used database. It creates concurrent transactions against the actual RPC and checks global, monthly, minute, duplicate, pause and role restrictions. It truncates local test usage as it changes scenarios; it must never target the hosted project.

For local Edge Function integration without AudD charges, set a dummy `AUDD_API_TOKEN` and `SHALINX_MOCK_AUDD_URL=http://host.docker.internal:8765/` in ignored `supabase/functions/.env`, run `supabase start`, and start `tests/mock_audd.py --bind 0.0.0.0` in a separate terminal. This bind is only for local Docker access; stop the mock after testing. Enable the **local** config row with small limits, then run `supabase functions serve recognize`. If the Edge runtime shares the host network, use `http://127.0.0.1:8765/` and the mock's default loopback bind instead. A hosted deployment always uses `https://api.audd.io/` regardless of this mock variable. The mock address is server environment configuration, not a client request parameter.

Current automated tests do not run a local Supabase stack on ljubljana because neither Supabase CLI nor Docker/Postgres is installed in the development shell. Complete the PostgreSQL and authenticated HTTP checks before treating the safeguards as verified.

## Linux desktop modes

The bundled Supabase URL and publishable key are public client identifiers; override either with `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` for development. Hosted recognition is the default and requires sign-in, but no client AudD token. History and sign-in continue to work while recognition is paused or quota is exhausted. Cloud history refreshes at sign-in, after a match, manually, and every 60 seconds. Deleting a synced row still hides it only on that device.

Developers can explicitly choose direct bring-your-own-key recognition with `SHALINX_RECOGNITION_MODE=direct` and their own `AUDD_API_TOKEN`. That call goes straight to AudD under the developer's own credential and billing; it does not use the hosted quota. There is no automatic fallback from hosted recognition to direct mode.
