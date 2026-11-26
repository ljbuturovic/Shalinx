-- Apply manually in the Supabase SQL Editor after the v0.2 migration.
-- Recognition stays paused until an administrator explicitly enables it.
begin;
create schema if not exists private;
revoke all on schema private from public, anon, authenticated;

create table private.recognition_config (
    singleton boolean primary key default true check (singleton),
    enabled boolean not null default false,
    user_monthly_limit integer not null default 30 check (user_monthly_limit >= 0),
    user_minute_limit integer not null default 2 check (user_minute_limit >= 0),
    global_monthly_limit integer not null default 2000 check (global_monthly_limit >= 0)
);

insert into private.recognition_config(singleton) values (true);

create table private.recognition_attempts (
    -- Keep usage when an Auth user is removed, so global caps cannot be reset.
    user_id uuid not null,
    request_id uuid not null,
    reserved_at timestamptz not null,
    month_start date not null,
    primary key (user_id, request_id)
);

create index recognition_attempts_month_idx
    on private.recognition_attempts (month_start);
create index recognition_attempts_user_time_idx
    on private.recognition_attempts (user_id, reserved_at desc);

alter table private.recognition_config enable row level security;
alter table private.recognition_attempts enable row level security;
revoke all on private.recognition_config from public, anon, authenticated;
revoke all on private.recognition_attempts from public, anon, authenticated;

-- This RPC is called only with a server-side secret key. Its row lock serializes
-- all reservations, including those from different users and Edge instances.
create function public.reserve_recognition(p_user_id uuid, p_request_id uuid)
returns table(outcome text, monthly_remaining integer)
language plpgsql security definer set search_path = '' as $$
declare
    cfg private.recognition_config%rowtype;
    now_utc timestamptz;
    current_month date;
    user_month_count integer;
    user_minute_count integer;
    global_month_count integer;
begin
    select * into cfg from private.recognition_config where singleton = true for update;
    if not found or cfg.user_monthly_limit is null or cfg.user_minute_limit is null
       or cfg.global_monthly_limit is null or cfg.user_monthly_limit < 0
       or cfg.user_minute_limit < 0 or cfg.global_monthly_limit < 0 then
        return query select 'unavailable'::text, null::integer;
        return;
    end if;

    if exists (select 1 from private.recognition_attempts a
               where a.user_id = p_user_id and a.request_id = p_request_id) then
        return query select 'duplicate'::text, null::integer;
        return;
    end if;
    if not cfg.enabled then
        return query select 'paused'::text, null::integer;
        return;
    end if;

    now_utc := clock_timestamp();
    current_month := date_trunc('month', now_utc at time zone 'UTC')::date;
    select count(*) into user_month_count from private.recognition_attempts a
        where a.user_id = p_user_id and a.month_start = current_month;
    select count(*) into user_minute_count from private.recognition_attempts a
        where a.user_id = p_user_id and a.reserved_at > now_utc - interval '60 seconds';
    select count(*) into global_month_count from private.recognition_attempts a
        where a.month_start = current_month;

    if user_month_count >= cfg.user_monthly_limit then
        return query select 'monthly_exhausted'::text, 0::integer;
        return;
    end if;
    if user_minute_count >= cfg.user_minute_limit then
        return query select 'rate_limited'::text,
            (cfg.user_monthly_limit - user_month_count)::integer;
        return;
    end if;
    if global_month_count >= cfg.global_monthly_limit then
        return query select 'global_exhausted'::text,
            (cfg.user_monthly_limit - user_month_count)::integer;
        return;
    end if;

    insert into private.recognition_attempts(user_id, request_id, reserved_at, month_start)
        values (p_user_id, p_request_id, now_utc, current_month);
    return query select 'reserved'::text,
        (cfg.user_monthly_limit - user_month_count - 1)::integer;
end;
$$;

revoke all on function public.reserve_recognition(uuid, uuid) from public, anon, authenticated;
grant execute on function public.reserve_recognition(uuid, uuid) to service_role;

commit;

-- Administrator-only usage inspection (run in SQL Editor, not from a client):
-- select month_start, count(*) as global_requests from private.recognition_attempts
-- group by month_start order by month_start desc;
-- select user_id, month_start, count(*) as requests from private.recognition_attempts
-- group by user_id, month_start order by month_start desc, requests desc;
