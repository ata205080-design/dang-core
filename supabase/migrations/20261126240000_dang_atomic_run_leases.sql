-- Enforce the run lease at the database write boundary. Application checks alone
-- are insufficient because stale workers may still hold a valid service credential.
create or replace function private.enforce_agent_run_step_lease()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
begin
    if new.status in ('running', 'awaiting_approval', 'succeeded', 'failed', 'skipped') then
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

revoke all on function private.enforce_agent_run_step_lease() from public, anon, authenticated;

create trigger agent_run_steps_require_active_lease
before insert or update on public.agent_run_steps
for each row execute function private.enforce_agent_run_step_lease();
