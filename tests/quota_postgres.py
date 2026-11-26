#!/usr/bin/env python3
"""Run quota concurrency/security checks against a disposable LOCAL Supabase DB.

Requires PG_TEST_DSN and psycopg in a uv environment. Never points at production.
"""

from concurrent.futures import ThreadPoolExecutor
import os
from urllib.parse import urlparse
from uuid import uuid4

import psycopg


DSN = os.environ.get("PG_TEST_DSN", "")
if not DSN or urlparse(DSN).hostname not in {"localhost", "127.0.0.1"}:
    raise SystemExit("PG_TEST_DSN must point to a disposable local Supabase Postgres instance.")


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

user_a, user_b = uuid4(), uuid4()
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

for role in ("authenticated", "anon"):
    with psycopg.connect(DSN) as connection:
        connection.execute(f"set role {role}")
        for statement in (
            "select * from public.reserve_recognition(%s, %s)",
            "select * from private.recognition_attempts",
            "update private.recognition_config set enabled=true",
        ):
            try:
                connection.execute(statement, (user_a, uuid4()) if "%s" in statement else ())
            except psycopg.errors.InsufficientPrivilege:
                connection.rollback()
                connection.execute(f"set role {role}")
            else:
                raise AssertionError(f"{role} unexpectedly allowed: {statement}")

print("Local PostgreSQL quota concurrency and privilege checks passed.")
