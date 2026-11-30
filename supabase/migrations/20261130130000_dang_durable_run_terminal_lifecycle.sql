-- Fenced terminal transitions for durable agent runs.
-- Completion and lease release happen atomically in one database transaction.
-- Source-only: CI validates this on disposable PostgreSQL; never applied to production here.

begin;

create or replace function public.complete_agent_run(
    p_organization_id uuid,
    p_run_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_status text,
    p_error_code text default null,
    p_result_summary text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_organization_id is null
       or p_run_id is null
       or p_lease_token is null
       or p_worker_id is null
       or length(btrim(p_worker_id)) not between 1 and 128
       or p_status is null
       or p_status not in ('succeeded', 'failed', 'blocked', 'cancelled')
       or (p_error_code is not null and length(p_error_code) > 128)
       or (p_result_summary is not null and length(p_result_summary) > 4000)
       or (p_status = 'succeeded' and p_error_code is not null)
       or (p_status <> 'succeeded' and nullif(btrim(p_error_code), '') is null) then
        raise exception 'Invalid durable run completion request'
            using errcode = '22023';
    end if;

    -- Match claim_agent_run lock ordering: run first, lease second.
    select r.status
      into v_status
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.id = p_run_id
     for update;

    if not found or v_status <> 'running' then
        return false;
    end if;

    update public.agent_run_leases
       set expires_at = now(), heartbeat_at = now(), updated_at = now()
     where organization_id = p_organization_id
       and run_id = p_run_id
       and worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and expires_at > now();

    if not found then
        return false;
    end if;

    update public.agent_runs
       set status = p_status,
           finished_at = now(),
           error_code = p_error_code,
           result_summary = p_result_summary
     where organization_id = p_organization_id
       and id = p_run_id
       and status = 'running';

    return found;
end;
$$;

revoke all on function public.complete_agent_run(uuid, uuid, text, uuid, text, text, text)
    from public, anon, authenticated;
grant execute on function public.complete_agent_run(uuid, uuid, text, uuid, text, text, text)
    to service_role;

comment on function public.complete_agent_run(uuid, uuid, text, uuid, text, text, text) is
    'Atomically completes a running tenant run as succeeded, failed, blocked, or cancelled and expires its lease, requiring the current worker fencing token.';

commit;
