-- Permit a newly claimed run-lease owner to take over an unfinished step.
-- The BEFORE trigger remains the authoritative active-token check.
-- Source-only migration; do not apply without explicit deployment approval.
begin;

do $$
begin
    if to_regclass('public.agent_run_steps') is null
       or to_regclass('public.agent_run_leases') is null
       or to_regprocedure(
           'public.record_agent_run_step(uuid,uuid,integer,text,text,text,text,jsonb,jsonb,text,text,uuid,text)'
       ) is null
       or not exists (
           select 1
             from pg_trigger t
             join pg_class c on c.oid = t.tgrelid
             join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = 'public'
              and c.relname = 'agent_run_steps'
              and t.tgname = 'agent_run_steps_require_active_lease'
              and t.tgfoid = to_regprocedure('private.enforce_agent_run_step_lease()')
              and t.tgenabled <> 'D'
              and not t.tgisinternal
       ) then
        raise exception 'Run-step lease handoff prerequisites are missing; recover and verify the canonical baseline and preceding migrations first';
    end if;
end;
$$;

create or replace function public.record_agent_run_step(
    p_organization_id uuid,
    p_run_id uuid,
    p_step_index integer,
    p_step_type text,
    p_tool_key text,
    p_workflow_id text,
    p_status text,
    p_input_snapshot jsonb,
    p_output_snapshot jsonb,
    p_idempotency_key text,
    p_external_execution_id text,
    p_lease_token uuid,
    p_error_code text
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_saved boolean := false;
begin
    if p_step_index < 0
       or p_status not in ('pending', 'running', 'awaiting_approval', 'succeeded', 'failed', 'skipped')
       or p_input_snapshot is null or jsonb_typeof(p_input_snapshot) <> 'object'
       or p_output_snapshot is null or jsonb_typeof(p_output_snapshot) <> 'object'
       or pg_column_size(p_input_snapshot) > 65536
       or pg_column_size(p_output_snapshot) > 65536
       or (p_workflow_id is not null and length(p_workflow_id) not between 1 and 128)
       or (p_external_execution_id is not null and length(p_external_execution_id) > 256)
       or (p_idempotency_key is not null and length(p_idempotency_key) > 200) then
        raise exception 'Invalid run step payload';
    end if;

    if not exists (
        select 1 from public.agent_runs r
        where r.id = p_run_id and r.organization_id = p_organization_id
    ) then
        return false;
    end if;

    insert into public.agent_run_steps (
        organization_id, run_id, step_index, step_type, tool_key, workflow_id, status,
        input_snapshot, output_snapshot, input_fingerprint, idempotency_key,
        external_execution_id, lease_token, error_code, attempt, started_at,
        completed_at, updated_at
    ) values (
        p_organization_id, p_run_id, p_step_index, p_step_type, p_tool_key, p_workflow_id, p_status,
        p_input_snapshot, p_output_snapshot,
        encode(extensions.digest(convert_to(p_input_snapshot::text, 'UTF8'), 'sha256'), 'hex'),
        p_idempotency_key, p_external_execution_id, p_lease_token, p_error_code,
        case when p_status = 'running' then 1 else 0 end,
        case when p_status in ('running', 'succeeded', 'failed') then now() else null end,
        case when p_status in ('succeeded', 'failed', 'skipped') then now() else null end,
        now()
    )
    on conflict (organization_id, run_id, step_index) do update set
        step_type = excluded.step_type,
        tool_key = coalesce(agent_run_steps.tool_key, excluded.tool_key),
        workflow_id = coalesce(agent_run_steps.workflow_id, excluded.workflow_id),
        status = excluded.status,
        input_snapshot = excluded.input_snapshot,
        output_snapshot = excluded.output_snapshot,
        input_fingerprint = excluded.input_fingerprint,
        idempotency_key = coalesce(agent_run_steps.idempotency_key, excluded.idempotency_key),
        external_execution_id = coalesce(agent_run_steps.external_execution_id, excluded.external_execution_id),
        lease_token = coalesce(excluded.lease_token, agent_run_steps.lease_token),
        error_code = excluded.error_code,
        attempt = agent_run_steps.attempt + case when excluded.status = 'running' and agent_run_steps.status in ('failed', 'pending') then 1 else 0 end,
        started_at = coalesce(agent_run_steps.started_at, excluded.started_at),
        completed_at = excluded.completed_at,
        updated_at = now()
    -- Do not pin an unfinished step to its previous worker's token here.
    -- The BEFORE trigger validates EXCLUDED/new.lease_token against the live
    -- run lease, allowing a legitimate new owner to replace a stale token.
    where agent_run_steps.status <> 'succeeded'
    returning true into v_saved;

    return coalesce(v_saved, false);
end;
$$;

-- CREATE OR REPLACE preserves the existing function ACL. Reassert the intended
-- service-role-only boundary explicitly for reviewability.
revoke all on function public.record_agent_run_step(
    uuid, uuid, integer, text, text, text, text, jsonb, jsonb, text, text, uuid, text
) from public, anon, authenticated;
grant execute on function public.record_agent_run_step(
    uuid, uuid, integer, text, text, text, text, jsonb, jsonb, text, text, uuid, text
) to service_role;

commit;
