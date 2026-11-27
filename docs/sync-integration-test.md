# Shalinx v0.2 manual integration test

This checks history synchronization. For v0.3 hosted recognition and quota checks, use the [hosted recognition guide](hosted-recognition.md); its default mode needs no client AudD token.

Use two Linux machines, **ljubljana** and **basel**, and two different Supabase Auth users, **A** and **B**. Do not use a service-role key in either client.

1. In the Supabase dashboard, create users A and B manually under Authentication → Users with confirmed email addresses and passwords. Run [`supabase/migrations/20261126_recognitions.sql`](../supabase/migrations/20261126_recognitions.sql) once in the SQL Editor. Confirm RLS is enabled and only `SELECT` and `INSERT` are granted to `authenticated` for `public.recognitions`.
2. On both machines, install the same Shalinx version. For v0.2, set `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, and each machine's own `AUDD_API_TOKEN`. For v0.3, the public Supabase values are bundled and hosted recognition needs the v0.3 backend deployed and enabled. Launch `shalinx` and confirm the account label starts signed out.
3. On ljubljana, sign in as A. If prompted about older unassociated history, choose **No** for the first test. Identify one song. Confirm it appears locally and the sync status eventually shows zero pending uploads.
4. On basel, sign in as A and click **Refresh**. Confirm the same recognition appears once, with the same timestamp and metadata. Refresh repeatedly and confirm it remains a single row. Identify another song on basel and verify it appears on ljubljana after Refresh or the 30-second poll.
5. Temporarily block access to Supabase on basel while keeping AudD reachable. Identify a song. Confirm it remains locally with a pending upload. Restore Supabase connectivity and click **Refresh**. Confirm one cloud row appears and repeated refreshes do not create duplicates.
6. Sign out on basel. Confirm A's rows immediately disappear from the local table. Sign in as B. Confirm A's rows are absent. Identify a song as B and confirm it does not appear in A's view on ljubljana. Sign back in as A; A's rows should return and B's rows should be absent.
7. After applying the recognition deletion migration, as A delete a synced row on one machine. Confirm it disappears from Supabase and the other machine after refresh. Repeat with Supabase unavailable during deletion, then restore connectivity and confirm the queued deletion syncs. Confirm B cannot delete A's row.
8. Verify RLS directly using the **publishable key** and each user's access token. As A, `SELECT` filtered to B's `user_id` must return no rows, and an `INSERT` with `user_id = B` must fail. Repeat with roles reversed. A `DELETE` targeting B's row must leave B's row intact. An unauthenticated request cannot read, insert, or delete. Do not perform this test in the SQL Editor's privileged `postgres` session; that would bypass RLS.
9. Restart each app. If an OS Secret Service keyring is available, its account should restore. Otherwise the app should require sign-in again and must not show another account's local rows while signed out.

The cloud event ID is the stable UUID in `public.recognitions.id`. Multiple recognitions of the same title are separate events and should produce separate UUIDs.

For step 8, run this from a `uv` environment with `supabase` installed. It prompts for passwords without echoing them and uses only the publishable key. It intentionally attempts two rejected inserts; it creates no rows if RLS is correct.

```python
from datetime import datetime, timezone
from getpass import getpass
import os
from uuid import uuid4

from postgrest.exceptions import APIError
from supabase import create_client

url = os.environ["SUPABASE_URL"]
key = os.environ["SUPABASE_PUBLISHABLE_KEY"]
clients = {}
for name in ("A", "B"):
    email = input(f"{name} email: ")
    password = getpass(f"{name} password: ")
    client = create_client(url, key)
    response = client.auth.sign_in_with_password({"email": email, "password": password})
    clients[name] = (client, str(response.user.id))

for actor, other in (("A", "B"), ("B", "A")):
    client, _ = clients[actor]
    other_id = clients[other][1]
    assert client.table("recognitions").select("id").eq("user_id", other_id).execute().data == []
    forbidden = {
        "id": str(uuid4()), "user_id": other_id,
        "recognized_at": datetime.now(timezone.utc).isoformat(),
        "title": "RLS probe", "artist": "RLS probe", "metadata": {},
    }
    try:
        client.table("recognitions").insert(forbidden).execute()
    except APIError:
        print(f"{actor} cannot insert for {other}: OK")
    else:
        raise AssertionError(f"SECURITY FAILURE: {actor} inserted for {other}")

anonymous = create_client(url, key)
for operation in (
    lambda: anonymous.table("recognitions").select("id").limit(1).execute(),
    lambda: anonymous.table("recognitions").insert({
        "id": str(uuid4()), "user_id": clients["A"][1],
        "recognized_at": datetime.now(timezone.utc).isoformat(),
        "title": "RLS probe", "artist": "RLS probe", "metadata": {},
    }).execute(),
):
    try:
        operation()
    except APIError:
        pass
    else:
        raise AssertionError("SECURITY FAILURE: anonymous table access succeeded")
print("RLS isolation checks passed")
```
