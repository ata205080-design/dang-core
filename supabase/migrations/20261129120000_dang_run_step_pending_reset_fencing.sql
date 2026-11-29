-- Close a stale-worker state-reset gap in durable run-step writes.
-- Pending rows may be staged before a worker claims a run. Once a step has
-- advanced beyond pending, every subsequent mutation (including a reset to
-- pending) must carry the currently active run lease token.
begin;

create or replace function private.enforce_agent_run_step_lease()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
declare
    v_requires_lease boolean := new.status <> 'pending';
begin
    if tg_op = 'UPDATE' and old.status <> 'pending' then
        v_requires_lease := true;
    end if;

    if v_requires_lease then
        if new.lease_token is null or not exists (
            select 1
              from public.agent_run_leases l
             where l.organization_id = new.organization_id
               and l.run_id = new.run_id
               and l.lease_token = new.lease_token
               and l.expires_at > now()
        ) then
            raise exception 'Active run lease required for this step transition'
                using errcode = '42501';
        end if;
    end if;

    return new;
end;
$$;

revoke all on function private.enforce_agent_run_step_lease()
    from public, anon, authenticated;

commit;
