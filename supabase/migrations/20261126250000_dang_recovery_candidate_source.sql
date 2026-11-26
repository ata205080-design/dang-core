-- Tenant-scoped recovery candidate discovery for the service-side batch runner.
-- Source-only migration. Do not apply until the baseline migration chain is reconciled
-- and this migration has passed disposable-database and staging validation.

begin;

create or replace function public.list_recoverable_agent_runs(
    p_limit integer default 25
)
returns table (
    organization_id uuid,
    run_id uuid
)
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_limit < 1 or p_limit > 100 then
        raise exception 'Invalid recovery candidate limit';
    end if;

    return query
    select
        r.organization_id,
        r.id as run_id
    from public.agent_runs as r
    left join public.agent_run_leases as l
        on l.organization_id = r.organization_id
       and l.run_id = r.id
    where r.status in ('queued', 'running')
      and (l.run_id is null or l.expires_at <= now())
    order by r.created_at asc, r.id asc
    limit p_limit;
end;
$$;

revoke all on function public.list_recoverable_agent_runs(integer)
    from public, anon, authenticated;
grant execute on function public.list_recoverable_agent_runs(integer)
    to service_role;

commit;
