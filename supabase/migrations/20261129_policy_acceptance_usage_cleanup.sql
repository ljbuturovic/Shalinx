-- Apply after 20261128_account_deletion.sql. Enforcement stays OFF until
-- updated clients have reached users and the administrator opts in.
begin;

alter table private.recognition_config
    add column policy_version text not null default '2026-11-27',
    add column require_policy_acceptance boolean not null default false,
    add constraint policy_version_nonempty check (length(policy_version) between 1 and 64);

create table private.account_policy_acceptances (
    user_id uuid not null references auth.users(id) on delete cascade,
    policy_version text not null,
    age_16_plus_confirmed boolean not null check (age_16_plus_confirmed),
    terms_accepted boolean not null check (terms_accepted),
    privacy_acknowledged boolean not null check (privacy_acknowledged),
    accepted_at timestamptz not null default now(),
    primary key (user_id, policy_version)
);
alter table private.account_policy_acceptances enable row level security;
revoke all on private.account_policy_acceptances from public, anon, authenticated;

-- Both RPCs derive the owner from the verified JWT, never a client user ID.
create function public.account_policy_status()
returns table(policy_version text, accepted boolean, enforcement_enabled boolean)
language plpgsql stable security definer set search_path = '' as $$
begin
    if auth.uid() is null or not public.current_account_active() then
        raise exception 'active account required' using errcode = '42501';
    end if;
    return query
        select c.policy_version,
               exists (select 1 from private.account_policy_acceptances a
                       where a.user_id = auth.uid() and a.policy_version = c.policy_version),
               c.require_policy_acceptance
        from private.recognition_config c where c.singleton = true;
end;
$$;
revoke all on function public.account_policy_status() from public, anon;
grant execute on function public.account_policy_status() to authenticated;

create function public.accept_account_policy(
    p_expected_user_id uuid, p_policy_version text, p_age_16_plus boolean,
    p_terms_accepted boolean, p_privacy_acknowledged boolean)
returns void language plpgsql security definer set search_path = '' as $$
declare current_version text;
begin
    select c.policy_version into current_version from private.recognition_config c
        where c.singleton = true for update;
    if not found or auth.uid() is distinct from p_expected_user_id
       or not public.current_account_active() then
        raise exception 'active account required' using errcode = '42501';
    end if;
    if p_policy_version is distinct from current_version
       or p_age_16_plus is distinct from true
       or p_terms_accepted is distinct from true
       or p_privacy_acknowledged is distinct from true then
        raise exception 'current policy and all confirmations required' using errcode = '22023';
    end if;
    insert into private.account_policy_acceptances
        (user_id, policy_version, age_16_plus_confirmed, terms_accepted, privacy_acknowledged)
        values (auth.uid(), current_version, true, true, true)
        on conflict (user_id, policy_version) do nothing;
end;
$$;
revoke all on function public.accept_account_policy(uuid, text, boolean, boolean, boolean) from public, anon;
grant execute on function public.accept_account_policy(uuid, text, boolean, boolean, boolean) to authenticated;

-- Reservations are serialized on recognition_config. Check consent before
-- spending a quota slot or contacting AudD. Old clients remain functional
-- while require_policy_acceptance=false.
create or replace function public.reserve_recognition(p_user_id uuid, p_request_id uuid)
returns table(outcome text, monthly_remaining integer)
language plpgsql security definer set search_path = '' as $$
declare
    cfg private.recognition_config%rowtype;
    now_utc timestamptz;
    current_month date;
    user_month_count integer;
    user_minute_count integer;
    global_month_count bigint;
begin
    select * into cfg from private.recognition_config where singleton = true for update;
    if not found or cfg.user_monthly_limit is null or cfg.user_minute_limit is null
       or cfg.global_monthly_limit is null or cfg.user_monthly_limit < 0
       or cfg.user_minute_limit < 0 or cfg.global_monthly_limit < 0 then
        return query select 'unavailable'::text, null::integer;
        return;
    end if;
    if not exists (select 1 from auth.users where id = p_user_id)
       or exists (select 1 from private.deleting_accounts where user_id = p_user_id) then
        return query select 'account_deleting'::text, null::integer;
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
    if cfg.require_policy_acceptance and not exists (
        select 1 from private.account_policy_acceptances a
        where a.user_id = p_user_id and a.policy_version = cfg.policy_version
          and a.age_16_plus_confirmed and a.terms_accepted and a.privacy_acknowledged
    ) then
        return query select 'consent_required'::text, null::integer;
        return;
    end if;

    now_utc := clock_timestamp();
    current_month := date_trunc('month', now_utc at time zone 'UTC')::date;
    select count(*) into user_month_count from private.recognition_attempts a
        where a.user_id = p_user_id and a.month_start = current_month;
    select count(*) into user_minute_count from private.recognition_attempts a
        where a.user_id = p_user_id and a.reserved_at > now_utc - interval '60 seconds';
    select (select count(*) from private.recognition_attempts a
            where a.month_start = current_month)
         + (select coalesce(sum(attempts), 0) from private.anonymous_monthly_usage
            where month_start = current_month)
        into global_month_count;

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

-- Keep old-month identified rows for at least the full rolling minute, even
-- immediately after midnight UTC. Anonymous totals have no per-user window.
create function private.cleanup_expired_usage(p_now timestamptz default clock_timestamp())
returns void language plpgsql security invoker set search_path = '' as $$
declare
    cutoff_time timestamptz := p_now;
    current_month date := date_trunc('month', cutoff_time at time zone 'UTC')::date;
begin
    perform 1 from private.recognition_config where singleton = true for update;
    delete from private.recognition_attempts
        where month_start < current_month and reserved_at <= cutoff_time - interval '60 seconds';
    delete from private.anonymous_monthly_usage where month_start < current_month;
end;
$$;
revoke all on function private.cleanup_expired_usage(timestamptz) from public, anon, authenticated, service_role;

create extension if not exists pg_cron with schema pg_catalog;
grant usage on schema cron to postgres;
grant all privileges on all tables in schema cron to postgres;
select cron.schedule('shalinx-expired-usage', '5 * * * *',
    'select private.cleanup_expired_usage()');

commit;
