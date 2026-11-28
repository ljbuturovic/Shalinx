-- Apply after all three 20261126/20261127 migrations, before deploying v0.6 functions.
-- Review the live schema for additional auth.users references and Storage owners first.
begin;

create table private.deleting_accounts (
    user_id uuid primary key references auth.users(id) on delete cascade,
    started_at timestamptz not null default now()
);

create table private.anonymous_monthly_usage (
    month_start date primary key,
    attempts bigint not null default 0 check (attempts >= 0)
);

alter table private.deleting_accounts enable row level security;
alter table private.anonymous_monthly_usage enable row level security;
revoke all on private.deleting_accounts from public, anon, authenticated;
revoke all on private.anonymous_monthly_usage from public, anon, authenticated;

-- Called only by the authenticated deletion Edge Function with a server-side key.
-- The config lock is shared with reserve_recognition, so no attempt can be added
-- between anonymizing a user's attempts and marking that account as deleting.
create function public.begin_account_deletion(p_user_id uuid, p_session_id uuid)
returns void language plpgsql security definer set search_path = '' as $$
begin
    perform 1 from private.recognition_config where singleton = true for update;
    if not found then
        raise exception 'recognition configuration unavailable';
    end if;
    if not exists (select 1 from auth.users where id = p_user_id) then
        raise exception 'auth user not found';
    end if;
    if not exists (select 1 from auth.sessions
                   where id = p_session_id and user_id = p_user_id) then
        raise exception 'auth session not found';
    end if;
    insert into private.deleting_accounts(user_id) values (p_user_id)
        on conflict (user_id) do nothing;
    insert into private.anonymous_monthly_usage(month_start, attempts)
        select month_start, count(*) from private.recognition_attempts
        where user_id = p_user_id group by month_start
        on conflict (month_start) do update set
            attempts = private.anonymous_monthly_usage.attempts + excluded.attempts;
    delete from private.recognition_attempts where user_id = p_user_id;
end;
$$;
revoke all on function public.begin_account_deletion(uuid, uuid) from public, anon, authenticated;
grant execute on function public.begin_account_deletion(uuid, uuid) to service_role;

-- A stale JWT is not sufficient to read or recreate history after the Auth
-- user is deleted, nor while the account is marked for deletion.
create function public.current_account_active()
returns boolean language sql stable security definer set search_path = '' as $$
    select auth.uid() is not null
       and exists (select 1 from auth.users u where u.id = auth.uid())
       and not exists (select 1 from private.deleting_accounts d where d.user_id = auth.uid());
$$;
revoke all on function public.current_account_active() from public, anon;
grant execute on function public.current_account_active() to authenticated;

-- RLS checks use a statement snapshot. An insert already in flight could pass
-- its RLS check just before deletion begins. The trigger serializes inserts
-- with deletion and reservations on the same row lock, then checks again with
-- a fresh statement snapshot after acquiring the lock.
create function private.guard_recognition_insert()
returns trigger language plpgsql volatile security definer set search_path = '' as $$
begin
    perform 1 from private.recognition_config where singleton = true for update;
    if not found or not exists (select 1 from auth.users where id = new.user_id)
       or exists (select 1 from private.deleting_accounts where user_id = new.user_id) then
        raise exception 'account unavailable for history insert' using errcode = '42501';
    end if;
    return new;
end;
$$;
revoke all on function private.guard_recognition_insert() from public, anon, authenticated;
create trigger guard_recognition_insert before insert on public.recognitions
    for each row execute function private.guard_recognition_insert();

drop policy if exists "Read own recognitions" on public.recognitions;
drop policy if exists "Insert own recognitions" on public.recognitions;
drop policy if exists "Delete own recognitions" on public.recognitions;
create policy "Read own recognitions" on public.recognitions for select to authenticated
    using ((select auth.uid()) = user_id and (select public.current_account_active()));
create policy "Insert own recognitions" on public.recognitions for insert to authenticated
    with check ((select auth.uid()) = user_id and (select public.current_account_active()));
create policy "Delete own recognitions" on public.recognitions for delete to authenticated
    using ((select auth.uid()) = user_id and (select public.current_account_active()));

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

commit;
