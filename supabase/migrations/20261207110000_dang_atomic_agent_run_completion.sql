-- Atomically finalize a durable Agent run and release its exact active lease.
-- Additive source migration. Disposable CI only; do not apply to production without approval.
begin;

create or replace function public.finish_agent_run(
    p_organization_id uuid,
    p_run_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_status text,
    p_error_code text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
    v_lease public.agent_run_leases%rowtype;
begin
    if p_organization_id is null
       or p_run_id is null
       or length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_token is null
       or p_status not in ('succeeded', 'blocked', 'failed', 'cancelled')
       or (p_status = 'succeeded' and p_error_code is not null)
       or (p_status <> 'succeeded'
           and (p_error_code is null or length(btrim(p_error_code)) not between 1 and 128)) then
        raise exception 'Invalid Agent run completion request'
            using errcode = '22023';
    end if;

    select * into v_run
      from public.agent_runs r
     where r.id = p_run_id
       and r.organization_id = p_organization_id
     for update;

    if not found then
        return false;
    end if;

    -- Idempotent acknowledgement of an already committed identical terminal result.
    if v_run.status in ('succeeded', 'blocked', 'failed', 'cancelled') then
        return v_run.status = p_status
           and v_run.error_code is not distinct from p_error_code;
    end if;

    if v_run.status <> 'running' then
        return false;
    end if;

    select * into v_lease
      from public.agent_run_leases l
     where l.organization_id = p_organization_id
       and l.run_id = p_run_id
     for update;

    if not found
       or v_lease.worker_id <> btrim(p_worker_id)
       or v_lease.lease_token <> p_lease_token
       or v_lease.expires_at <= now() then
        return false;
    end if;

    update public.agent_runs
       set status = p_status,
           error_code = p_error_code,
           finished_at = now()
     where id = p_run_id
       and organization_id = p_organization_id
       and status = 'running';

    if not found then
        return false;
    end if;

    update public.agent_run_leases
       set expires_at = now(),
           heartbeat_at = now(),
           updated_at = now()
     where organization_id = p_organization_id
       and run_id = p_run_id
       and worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and expires_at > now();

    if not found then
        raise exception 'Agent run lease changed during terminal transition'
            using errcode = '40001';
    end if;

    return true;
end;
$$;

revoke all on function public.finish_agent_run(uuid, uuid, text, uuid, text, text)
    from public, anon, authenticated;
grant execute on function public.finish_agent_run(uuid, uuid, text, uuid, text, text)
    to service_role;

commit;
