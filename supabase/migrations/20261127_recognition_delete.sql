-- Allow a signed-in user to delete only their own recognition events.
-- Apply after 20261126_recognitions.sql. No quota or accounting tables change.
grant delete on table public.recognitions to authenticated;

do $$
begin
    if not exists (
        select 1 from pg_policies
        where schemaname = 'public' and tablename = 'recognitions'
          and policyname = 'Delete own recognitions'
    ) then
        create policy "Delete own recognitions"
            on public.recognitions for delete to authenticated
            using ((select auth.uid()) = user_id);
    end if;
end $$;
