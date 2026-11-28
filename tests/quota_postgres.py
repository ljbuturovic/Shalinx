#!/usr/bin/env python3
"""Run quota concurrency/security checks against a disposable LOCAL Supabase DB.

Requires PG_TEST_DSN and psycopg in a uv environment. Never points at production.
"""

from concurrent.futures import ThreadPoolExecutor
import os
from urllib.parse import urlparse
from uuid import UUID, uuid4

import psycopg


DSN = os.environ.get("PG_TEST_DSN", "")
if not DSN or urlparse(DSN).hostname not in {"localhost", "127.0.0.1"}:
    raise SystemExit("PG_TEST_DSN must point to a disposable local Supabase Postgres instance.")
try:
    user_a = UUID(os.environ["PG_TEST_USER_A"])
    user_b = UUID(os.environ["PG_TEST_USER_B"])
    session_a = UUID(os.environ["PG_TEST_SESSION_A"])
except (KeyError, ValueError) as exc:
    raise SystemExit("Provide disposable local Auth users PG_TEST_USER_A/B and PG_TEST_SESSION_A.") from exc


def reserve(user_id, request_id):
    with psycopg.connect(DSN) as connection:
        connection.execute("set role service_role")
        outcome = connection.execute(
            "select outcome from public.reserve_recognition(%s, %s)",
            (user_id, request_id),
        ).fetchone()[0]
        connection.commit()
        return outcome


def configure(*, enabled=True, user_monthly=100, user_minute=100, global_monthly=100):
    with psycopg.connect(DSN) as connection:
        connection.execute("truncate private.recognition_attempts")
        connection.execute("""
            update private.recognition_config
            set enabled=%s, user_monthly_limit=%s,
                user_minute_limit=%s, global_monthly_limit=%s
            where singleton=true
        """, (enabled, user_monthly, user_minute, global_monthly))


def parallel(calls):
    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(lambda args: reserve(*args), calls))


with psycopg.connect(DSN) as connection:
    if connection.execute("select count(*) from private.recognition_attempts").fetchone()[0]:
        raise SystemExit("Use a fresh disposable local DB: usage records already exist.")
    if connection.execute("select count(*) from private.recognition_config").fetchone()[0] != 1:
        raise SystemExit("Apply the v0.3 migration to the local test DB first.")
    if connection.execute("select count(*) from private.anonymous_monthly_usage").fetchone()[0]:
        raise SystemExit("Use a fresh disposable local DB: anonymous usage already exists.")
    if connection.execute("select count(*) from auth.users where id in (%s, %s)",
                          (user_a, user_b)).fetchone()[0] != 2:
        raise SystemExit("Both disposable users must exist in local Auth.")
    if not connection.execute("select 1 from auth.sessions where id=%s and user_id=%s",
                              (session_a, user_a)).fetchone():
        raise SystemExit("PG_TEST_SESSION_A must belong to disposable user A.")

configure(global_monthly=1)
outcomes = parallel([(user_a if index % 2 else user_b, uuid4()) for index in range(8)])
assert outcomes.count("reserved") == 1, outcomes
assert outcomes.count("global_exhausted") == 7, outcomes

configure(user_monthly=2)
outcomes = parallel([(user_a, uuid4()) for _ in range(8)])
assert outcomes.count("reserved") == 2, outcomes
assert outcomes.count("monthly_exhausted") == 6, outcomes

configure(user_minute=2)
outcomes = parallel([(user_a, uuid4()) for _ in range(8)])
assert outcomes.count("reserved") == 2, outcomes
assert outcomes.count("rate_limited") == 6, outcomes

configure()
request_id = uuid4()
outcomes = parallel([(user_a, request_id) for _ in range(8)])
assert outcomes.count("reserved") == 1, outcomes
assert outcomes.count("duplicate") == 7, outcomes

configure(enabled=False)
assert reserve(user_a, uuid4()) == "paused"

# Rollout defaults to off. An authenticated user can accept only their own
# current version after all three confirmations; the gate blocks before quota.
with psycopg.connect(DSN) as connection:
    version, enforced = connection.execute("""
        select policy_version, require_policy_acceptance
        from private.recognition_config where singleton=true
    """).fetchone()
    assert enforced is False
    connection.execute("set role authenticated")
    connection.execute("select set_config('request.jwt.claim.sub', %s, true)", (str(user_b),))
    connection.execute("select set_config('request.jwt.claims', %s, true)",
                       (f'{{"sub":"{user_b}"}}',))
    assert connection.execute("select accepted from public.account_policy_status()").fetchone()[0] is False
    try:
        connection.execute("select public.accept_account_policy(%s, %s, true, true, true)",
                           (user_a, version))
    except psycopg.errors.InsufficientPrivilege:
        connection.rollback()
    else:
        raise AssertionError("Cross-account acceptance was allowed")
with psycopg.connect(DSN) as connection:
    connection.execute("set role authenticated")
    connection.execute("select set_config('request.jwt.claim.sub', %s, true)", (str(user_b),))
    connection.execute("select set_config('request.jwt.claims', %s, true)",
                       (f'{{"sub":"{user_b}"}}',))
    try:
        connection.execute("select public.accept_account_policy(%s, %s, true, true, false)",
                           (user_b, version))
    except psycopg.errors.InvalidParameterValue:
        connection.rollback()
    else:
        raise AssertionError("Partial acceptance was allowed")
with psycopg.connect(DSN) as connection:
    connection.execute("set role authenticated")
    connection.execute("select set_config('request.jwt.claim.sub', %s, true)", (str(user_b),))
    connection.execute("select set_config('request.jwt.claims', %s, true)",
                       (f'{{"sub":"{user_b}"}}',))
    connection.execute("select public.accept_account_policy(%s, %s, true, true, true)",
                       (user_b, version))
    assert connection.execute("select accepted from public.account_policy_status()").fetchone()[0] is True
configure()
assert reserve(user_a, uuid4()) == "reserved"  # Legacy clients work while gate is off.
configure()
with psycopg.connect(DSN) as connection:
    connection.execute("update private.recognition_config set require_policy_acceptance=true")
assert reserve(user_a, uuid4()) == "consent_required"
assert reserve(user_b, uuid4()) == "reserved"
with psycopg.connect(DSN) as connection:
    connection.execute("update private.recognition_config set policy_version='next-policy'")
assert reserve(user_b, uuid4()) == "consent_required"
with psycopg.connect(DSN) as connection:
    connection.execute("update private.recognition_config set require_policy_acceptance=false")

# Simulate a midnight UTC cleanup without waiting for real time. The prior
# month's last 60 seconds must remain for the rolling rate limit.
configure()
with psycopg.connect(DSN) as connection:
    connection.execute("""
        insert into private.recognition_attempts(user_id, request_id, reserved_at, month_start)
        values (%s,%s,'2030-01-31 23:58:00+00','2030-01-01'),
               (%s,%s,'2030-01-31 23:59:40+00','2030-01-01'),
               (%s,%s,'2030-02-01 00:00:01+00','2030-02-01')
    """, (user_b, uuid4(), user_b, uuid4(), user_b, uuid4()))
    connection.execute("""
        insert into private.anonymous_monthly_usage(month_start,attempts)
        values ('2030-01-01',3),('2030-02-01',2)
    """)
    connection.execute("select private.cleanup_expired_usage('2030-02-01 00:00:05+00')")
    assert connection.execute("select count(*) from private.recognition_attempts").fetchone()[0] == 2
    assert connection.execute("select attempts from private.anonymous_monthly_usage").fetchone()[0] == 2
    connection.execute("select private.cleanup_expired_usage('2030-02-01 00:01:00+00')")
    assert connection.execute("select count(*) from private.recognition_attempts").fetchone()[0] == 1
    connection.execute("truncate private.recognition_attempts, private.anonymous_monthly_usage")
    connection.execute("""
        update private.recognition_config
        set user_minute_limit=1, require_policy_acceptance=false
    """)
    connection.execute("""
        insert into private.recognition_attempts(user_id,request_id,reserved_at,month_start)
        values (%s,%s,now()-interval '5 seconds',
                (date_trunc('month',now() at time zone 'UTC')-interval '1 month')::date)
    """, (user_b, uuid4()))
    connection.execute("select private.cleanup_expired_usage()")
assert reserve(user_b, uuid4()) == "rate_limited"

# The deletion marker and anonymous monthly count must preserve consumed
# global capacity while preventing a stale JWT/user ID from reserving again.
configure(global_monthly=1)
assert reserve(user_a, uuid4()) == "reserved"
with psycopg.connect(DSN) as connection:
    before = connection.execute("select count(*) from private.recognition_attempts").fetchone()[0]
    connection.execute("set role service_role")
    connection.execute("select public.begin_account_deletion(%s, %s)", (user_a, session_a))
    connection.execute("select public.begin_account_deletion(%s, %s)", (user_a, session_a))
    connection.commit()
    after = connection.execute("select coalesce(sum(attempts),0) from private.anonymous_monthly_usage").fetchone()[0]
    assert before == after == 1
    assert connection.execute("select count(*) from private.recognition_attempts where user_id=%s",
                              (user_a,)).fetchone()[0] == 0
assert reserve(user_a, uuid4()) == "account_deleting"
assert reserve(user_b, uuid4()) == "global_exhausted"
with psycopg.connect(DSN) as connection:
    connection.execute("set role service_role")
    try:
        connection.execute("""insert into public.recognitions
            (id, user_id, recognized_at, title, artist)
            values (%s, %s, now(), 'Blocked', 'Test')""", (uuid4(), user_a))
    except psycopg.errors.InsufficientPrivilege:
        connection.rollback()
    else:
        raise AssertionError("Deleting account unexpectedly inserted history")

for role in ("authenticated", "anon"):
    with psycopg.connect(DSN) as connection:
        connection.execute(f"set role {role}")
        for statement in (
            "select * from public.reserve_recognition(%s, %s)",
            "select public.begin_account_deletion(%s, %s)",
            "select * from private.recognition_attempts",
            "select * from private.anonymous_monthly_usage",
            "select * from private.account_policy_acceptances",
            "select private.cleanup_expired_usage()",
            "update private.recognition_config set enabled=true",
        ):
            try:
                connection.execute(statement, (user_a, uuid4()) if "%s" in statement else ())
            except psycopg.errors.InsufficientPrivilege:
                connection.rollback()
                connection.execute(f"set role {role}")
            else:
                raise AssertionError(f"{role} unexpectedly allowed: {statement}")

print("Local PostgreSQL quota, anonymization and privilege checks passed.")
