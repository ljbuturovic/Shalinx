-- Run once in the Supabase SQL Editor. No service-role key is needed by clients.
create table if not exists public.recognitions (
    id uuid primary key,
    user_id uuid not null references auth.users(id) on delete cascade,
    recognized_at timestamptz not null,
    title text not null,
    artist text not null,
    album text,
    release_date text,
    song_link text,
    metadata jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

create index if not exists recognitions_user_time_idx
    on public.recognitions (user_id, recognized_at desc, id desc);

alter table public.recognitions enable row level security;

-- Explicit grants work even when automatic Data API grants are disabled.
revoke all on table public.recognitions from public, anon, authenticated;
grant usage on schema public to authenticated;
grant select, insert on table public.recognitions to authenticated;

create policy "Read own recognitions"
    on public.recognitions for select to authenticated
    using ((select auth.uid()) = user_id);

create policy "Insert own recognitions"
    on public.recognitions for insert to authenticated
    with check ((select auth.uid()) = user_id);
