# Shalinx v0.3 — Hosted music recognition and financial safeguards

## Context and objective

Shalinx is a working Python/PySide6 Linux desktop application distributed through PyPI (`pipx install shalinx`). It captures desktop audio using FFmpeg, recognizes songs using AudD, and stores history in SQLite. Version 0.2 added Supabase email/password authentication and cloud history synchronization. History from ljubljana is now visible on basel after clicking Refresh. The future iPhone app will use the same backend.

The objective of v0.3 is to eliminate the need for users to create an AudD account or supply an AudD API token. The developer will subsidize modest recognition usage, but must have hard server-side controls against unexpected costs and abuse.

Inspect the existing repository, migrations, tests and configuration before implementing. Extend the working application rather than rewriting it.

## 1. Architecture

- Create a Supabase Edge Function, e.g. `recognize`, which receives a short audio recording from an authenticated Shalinx client, enforces usage limits, forwards the recording to AudD using a server-side secret, and returns recognition results.
- Store the developer's AudD token only as an Edge Function secret (`AUDD_API_TOKEN`). Never embed it in a distributed client, return it in responses, write it to logs, commit it to Git, or store it in a client-accessible database table.
- The function must work for both the existing Linux client and the future iOS client. Define and document a simple versioned HTTP contract (audio format, authentication, request ID, response fields and errors).
- Reuse the existing Supabase project and authentication. The client must send the current user's access token as a bearer token; the function must verify that token using supported Supabase authentication mechanisms and derive the user ID from the verified identity, never from a client-supplied user ID. Do not treat the publishable key as proof of authentication. Account for the project's publishable-key format and current Edge Function JWT verification behavior; never disable authentication as a workaround.
- Preserve the current `public.recognitions` schema, RLS policies, SQLite history and sync behavior. Do not introduce a second recognition history or change the history ownership model. The existing client can continue saving successful results locally and syncing them to the recognition table.
- Include the Supabase project URL and publishable key in the distributed application configuration so users do not have to supply either value. Allow developer/test overrides. These values are public configuration, not privileged credentials. Do not include a database password, secret/service-role key, or other privileged credential in a client.

## 2. Server-controlled configuration

Add a small, version-controlled SQL migration for recognition configuration and usage accounting. Use separate tables or another straightforward PostgreSQL design. All configuration is editable by the project administrator through the Supabase dashboard (Table Editor or documented SQL); no custom admin GUI is required.

Proposed initial production settings, adjustable without a client release:

| Setting | Initial value |
|---|---:|
| Subsidized recognition enabled | false until deployment and tests are complete |
| Monthly requests per user | 30 |
| Requests per user per rolling 60 seconds | 2 |
| Global monthly requests | 2,000 |

Use UTC calendar months initially. Document that this is a request-count cap, not a guaranteed dollar cap or necessarily AudD's billing cycle. At an assumed $5/1,000 requests, 2,000 requests correspond to approximately $10 in request charges; actual subscription minimums, billing cycles, other API consumers and provider pricing may differ. The developer should verify the AudD plan and any provider-side spending controls before enabling public access. Prefer a dedicated server-side AudD credential for this application if the provider supports it.

The pause switch must prevent new upstream requests once disabled, regardless of client version. Already authorized/in-flight requests may still finish; document this explicitly. Disabling recognition or reaching a quota must not disable sign-in, existing history, or cloud synchronization.

Configuration must fail closed: absent, invalid or inaccessible configuration, or unavailable quota accounting, must result in no AudD request. Validate limits (nonnegative integers, with zero meaning no requests). Do not allow ordinary clients to modify limits, reset usage, or enable recognition.

## 3. Atomic quota enforcement — critical requirement

Implement a PostgreSQL transaction/RPC to authorize and reserve each upstream request before AudD is contacted. Use a simple concurrency-safe design, e.g. lock the singleton configuration row while checking and reserving against global and per-user usage. At this project's expected traffic, simplicity is more important than maximizing throughput.

- Check enabled status, per-user monthly allowance, per-user rolling 60-second limit, and global monthly allowance in the same atomic transaction.
- Charge one reservation for every attempted upstream call, including no-match results, upstream errors and uncertain network outcomes. Do not automatically refund failed calls; this is deliberately conservative. Invalid or unauthorized client requests rejected before reservation do not consume an AudD allowance.
- Commit the reservation before contacting AudD. If the reservation fails or its result is uncertain, do not call AudD. Never perform a separate non-atomic read/check/increment sequence in the Edge Function.
- Require a client-generated UUID request ID. Reuse the same ID for retries of the same user action. Scope it to the authenticated user and enforce uniqueness in the database. A duplicate request must not cause another AudD call, including concurrent duplicates and retries following a timeout. A duplicate may return a previously saved result if implemented safely, or a documented duplicate/pending response. Exact-once completion across a third-party network is not required; preventing additional paid calls is the priority.
- No automatic retry of an AudD request. A deliberate new recognition attempt requires a new request ID and a new quota reservation.
- Derive periods and timestamps from the database/server clock, not the client. Use durable usage records or counters sufficient for auditing and administrative visibility. Include a simple query/view for monthly global utilization and per-user usage. Avoid storing audio or unnecessary personal data in usage records.
- Ensure simultaneous requests from multiple devices and users cannot exceed either cap. Handle month boundaries consistently; in-flight reservations belong to their reservation month.

## 4. Backend security and privacy

- Enable RLS on new tables. Explicitly revoke unnecessary privileges from `public`, `anon`, and `authenticated`; do not depend on automatic Data API grants (disabled in this project).
- Restrict quota/configuration tables and quota-reservation RPC to the trusted server-side role. Normal users must not be able to invoke the quota RPC directly, spoof another user, edit usage or change the pause switch. If using a SECURITY DEFINER function, set a safe search_path, schema-qualify objects, and explicitly revoke default PUBLIC execution privileges before granting only the required trusted role. If privileged server credentials are used, keep them within the Edge Function only.
- Validate authentication and request shape before reserving quota. Enforce conservative audio size and content-type limits compatible with the existing 10-second mono WAV capture, e.g. a 2 MiB maximum audio payload plus bounded multipart overhead. Validate WAV structure and duration (or explicitly document an equivalent bounded input format). Do not trust Content-Length or MIME alone; bound actual bytes read. Reject malformed, oversized and unsupported uploads. Set explicit upstream timeouts.
- Do not save audio in Supabase Storage or the database. Do not log raw audio, tokens, passwords, Authorization headers, upstream credentials, or full upstream responses containing secrets. Return sanitized errors. The function forwards the recording only to AudD over HTTPS.
- Keep public registration out of scope for now: existing manually provisioned, verified users are sufficient for testing. Ensure the Supabase Auth signup setting is disabled for the initial private rollout, or document the dashboard step to disable it. Before public registration is enabled, review signup abuse protections (email verification, CAPTCHA or equivalent, rate limits). Per-user quotas alone do not stop someone creating many accounts; the global cap remains mandatory.
- Inspect the existing session handling and RLS policies for regressions. No new anonymous recognition endpoint or automatic fallback to an unsecured path.

## 5. Linux client changes

- Hosted recognition should be the default. A signed-in user can click the existing Identify button without configuring an AudD token. Reuse the existing capture pipeline, GUI, metadata mapping, SQLite storage, album artwork behavior and history sync.
- If signed out, explain that signing in is required for subsidized recognition. Existing local history remains available according to the existing account-isolation rules.
- Remove the token setup requirement from normal onboarding. The existing direct AudD integration may remain only as an explicit, optional developer/BYOK mode if keeping it is simpler. Never silently fall back to direct AudD or bypass server quotas. Document that the optional mode uses the user's own credential and billing, not the developer's.
- Handle signed-out/expired sessions, recognition paused, per-minute limit, personal monthly allowance exhausted, global allowance exhausted, no-match results, network errors, duplicate requests and upstream failures with concise user-facing messages. Refresh expired sessions using the existing auth mechanism; do not automatically start a second paid recognition after an ambiguous failure.
- Keep all audio capture and network operations off the GUI thread. Prevent simultaneous recognition attempts from the same client. If practical, display the personal monthly allowance remaining as returned by the server (not a client-estimated counter); avoid exposing detailed global usage to normal users.
- Add automatic cloud history refresh every 60 seconds while signed in, plus on application startup/sign-in and after successful recognition, using the existing synchronization code. Keep the manual Refresh button. Avoid overlapping sync operations, redundant timers and blocking the GUI. Preserve offline handling and existing account isolation. No Supabase Realtime/WebSocket implementation is needed.
- Do not change the append-only cloud history model or introduce synchronized deletion in this release. Preserve existing local history and document any current deletion limitations.

## 6. Deployment and documentation

- Add the SQL migration and Edge Function source to the repository, following the existing project layout or standard Supabase CLI layout. Do not rewrite the already deployed v0.2 migration.
- Provide exact instructions for the developer to run the new SQL migration in Supabase SQL Editor, set `AUDD_API_TOKEN` in the project's Edge Function secrets, and deploy the function (Supabase CLI or dashboard, whichever is appropriate for the implementation). Provide instructions to obtain any non-secret project reference needed. Do not request that the developer paste real secrets into Codex/chat or shell history; prefer the dashboard secret form or a securely handled local secret input.
- Document how to confirm the function is authenticated, how to inspect utilization, change each limit, pause/resume recognition, and enable the service after testing. Include SQL examples or dashboard steps for these admin operations.
- Provide development configuration and a mock AudD endpoint/test seam that cannot be controlled by ordinary remote clients. Do not consume paid AudD requests in automated tests.
- Verify relevant current Supabase and AudD documentation where necessary; do not assume provider pricing, billing-cycle behavior or gateway JWT settings.
- Do not execute migrations against the live project, deploy remote functions, enable recognition, publish to PyPI, or perform billable live recognition calls without explicit developer approval. Prepare artifacts and instructions instead.

## 7. Acceptance tests

Automated tests should cover the Python client and backend, including PostgreSQL-level integration tests (local Supabase/Postgres where practical) for the quota transaction. Mock upstream calls and assert their actual invocation counts; a mocked counter alone is not proof of concurrency safety. If local backend integration tests cannot be run, provide reproducible test scripts and report the limitation.

Required scenarios:

1. Authenticated user with available quota gets a normal recognition response; no client AudD token required.
2. No-match and upstream failure each consume one reservation. A timeout does not trigger a second upstream call.
3. Missing, invalid and expired authentication are rejected without an upstream call. A forged user ID cannot impersonate another user.
4. Third request within a rolling minute is blocked under the default limit. Request 31 in a UTC month is blocked under the default personal allowance.
5. Global limit is enforced across multiple users and devices, including concurrent calls at the final available slot. Per-user monthly and rolling limits are also concurrency-safe.
6. Repeated or concurrent use of the same request UUID never causes more than one upstream call.
7. Pause switch blocks new reservations immediately. Missing/invalid configuration and database errors fail closed. History remains accessible and synchronization works.
8. Ordinary authenticated users and anonymous callers cannot edit limits, modify usage, directly reserve quota or read other users' private data via the Data API.
9. Invalid or oversized audio is rejected without contacting AudD. No secret or raw audio is written to logs or persistent storage.
10. Existing SQLite data, account isolation, local operation of history, cloud sync, and the PyPI installation workflow are preserved.
11. A new song appears on the other signed-in Linux machine within the polling interval under normal network conditions, without clicking Refresh.

Manual live smoke test after deployment and explicit approval: set small temporary limits (e.g. 2 per user/month, 3 global), enable recognition, recognize a song on ljubljana and on basel using the same Shalinx account without an AudD token, verify shared usage and automatic history refresh, verify quota and pause rejection, then restore the intended limits. Use a second account if needed to test the global cap. Do not reset real usage just to make a test pass; distinguish test reservations from genuine billable usage. Return the service to paused if validation is incomplete.

## 8. Out of scope

- iPhone app (next release), public signup UX, Google/Apple sign-in.
- Payments, subscriptions, music purchasing and retailer integration.
- Custom administrative dashboard, major GUI redesign, new history schema, synchronized deletion.
- General-purpose rate-limiting framework, WebSockets, or additional infrastructure unless truly required.

Deliver the implementation, SQL migration, Edge Function source, tests, README updates and deployment instructions. Summarize what changed, what was actually tested, any limitations or security concerns, and the exact next steps for the developer. Prioritize simplicity, reliability and cost containment. Do not call this production-ready until the server-side safeguards have been verified.
