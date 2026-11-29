-- Durable run-step snapshots and tenant-scoped recovery reads.
-- Source-only migration. Apply only after explicit approval and staging validation.
begin;

alter table public.agent_run_steps
    add column input_snapshot jsonb not null default '{}'::jsonb,
    add column output_snapshot jsonb not null default '{}'::jsonb,
    add column workflow_id text,
    add column idempotency_key text,
    add column external_execution_id text,
    add column lease_token uuid,
    add column updated_at timestamptz not null default now();

create index agent_run_steps_external_execution_idx
    on public.agent_run_steps (organization_id, external_execution_id)
    where external_execution_id is not null;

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
       or (p_external_execution_id is not null and length(p_external_execution_id) > 256)
       or (p_workflow_id is not null and length(p_workflow_id) not between 1 and 128)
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
        tool_key = excluded.tool_key,
        workflow_id = coalesce(excluded.workflow_id, agent_run_steps.workflow_id),
        status = excluded.status,
        input_snapshot = excluded.input_snapshot,
        output_snapshot = excluded.output_snapshot,
        input_fingerprint = excluded.input_fingerprint,
        idempotency_key = coalesce(excluded.idempotency_key, agent_run_steps.idempotency_key),
        external_execution_id = coalesce(excluded.external_execution_id, agent_run_steps.external_execution_id),
        lease_token = coalesce(excluded.lease_token, agent_run_steps.lease_token),
        error_code = excluded.error_code,
        attempt = agent_run_steps.attempt + case when excluded.status = 'running' and agent_run_steps.status in ('failed', 'pending') then 1 else 0 end,
        started_at = coalesce(agent_run_steps.started_at, excluded.started_at),
        completed_at = excluded.completed_at,
        updated_at = now()
    where agent_run_steps.status <> 'succeeded'
    returning true into v_saved;

    return coalesce(v_saved, false);
end;
$$;

create or replace function public.get_agent_run_resume_state(
    p_organization_id uuid,
    p_run_id uuid
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_steps jsonb;
begin
    if not exists (
        select 1 from public.agent_runs r
        where r.id = p_run_id and r.organization_id = p_organization_id
    ) then
        return null;
    end if;

    select coalesce(jsonb_agg(jsonb_build_object(
        'step_index', s.step_index,
        'step_type', s.step_type,
        'tool_key', s.tool_key,
        'workflow_id', s.workflow_id,
        'status', s.status,
        'input_fingerprint', s.input_fingerprint,
        'input_snapshot', s.input_snapshot,
        'output_snapshot', s.output_snapshot,
        'idempotency_key', s.idempotency_key,
        'external_execution_id', s.external_execution_id,
        'error_code', s.error_code,
        'attempt', s.attempt,
        'started_at', s.started_at,
        'completed_at', s.completed_at,
        'updated_at', s.updated_at
    ) order by s.step_index), '[]'::jsonb)
    into v_steps
    from public.agent_run_steps s
    where s.organization_id = p_organization_id and s.run_id = p_run_id;

    return jsonb_build_object('run_id', p_run_id, 'steps', v_steps);
end;
$$;

revoke all on function public.record_agent_run_step(uuid, uuid, integer, text, text, text, text, jsonb, jsonb, text, text, uuid, text) from public, anon, authenticated;
revoke all on function public.get_agent_run_resume_state(uuid, uuid) from public, anon, authenticated;
grant execute on function public.record_agent_run_step(uuid, uuid, integer, text, text, text, text, jsonb, jsonb, text, text, uuid, text) to service_role;
grant execute on function public.get_agent_run_resume_state(uuid, uuid) to service_role;

commit;
