begin;

-- Keep payloads outside the Data API schema. No browser or direct service-role table access.
create table private.workflow_input_context (
    organization_id uuid not null,
    workflow_run_id uuid not null,
    envelope text not null check (
        length(envelope) <= 22100
        and envelope ~ '^v1\.[A-Za-z0-9_-]{1,32}\.[A-Za-z0-9_-]+$'
    ),
    primary key (organization_id, workflow_run_id),
    foreign key (organization_id, workflow_run_id)
        references public.workflow_runs (organization_id, id) on delete cascade
);

alter table public.workflow_step_runs
    add constraint workflow_step_runs_org_run_node_key
    unique (organization_id, workflow_run_id, node_id);

create table private.workflow_output_context (
    organization_id uuid not null,
    workflow_run_id uuid not null,
    node_id text not null,
    lease_generation bigint not null check (lease_generation > 0),
    envelope text not null check (
        length(envelope) <= 22100
        and envelope ~ '^v1\.[A-Za-z0-9_-]{1,32}\.[A-Za-z0-9_-]+$'
    ),
    primary key (organization_id, workflow_run_id, node_id),
    foreign key (organization_id, workflow_run_id, node_id)
        references public.workflow_step_runs (organization_id, workflow_run_id, node_id)
        on delete cascade
);

alter table private.workflow_input_context enable row level security;
alter table private.workflow_output_context enable row level security;
revoke all on private.workflow_input_context, private.workflow_output_context
    from public, anon, authenticated, service_role;

-- Execute the existing admission transition and audit in the same transaction as the payload.
-- The keyed context commitment is already included in p_trigger_fingerprint.
create function public.create_workflow_run_with_context(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_definition_version_id uuid,
    p_trigger_kind text,
    p_trigger_ref text,
    p_actor_user_id uuid,
    p_idempotency_key_hash text,
    p_trigger_fingerprint text,
    p_trigger_context_digest text,
    p_input_envelope text
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog
as $function$
declare
    v_run_id uuid;
begin
    if p_trigger_context_digest is null or p_input_envelope is null
       or length(p_input_envelope) > 22100
       or p_input_envelope !~ '^v1\.[A-Za-z0-9_-]{1,32}\.[A-Za-z0-9_-]+$' then
        raise exception 'WORKFLOW_CONTEXT_INPUT_INVALID' using errcode = '22023';
    end if;
    v_run_id := public.create_workflow_run(
        p_organization_id, p_workflow_registry_id, p_definition_version_id,
        p_trigger_kind, p_trigger_ref, p_actor_user_id, p_idempotency_key_hash,
        p_trigger_fingerprint, p_trigger_context_digest
    );
    -- Prevent an idempotent request from changing the committed input.
    if not exists (
        select 1 from public.workflow_runs r where r.organization_id = p_organization_id
          and r.id = v_run_id and r.trigger_context_digest = p_trigger_context_digest
    ) then
        raise exception 'WORKFLOW_CONTEXT_INPUT_CONFLICT' using errcode = '23505';
    end if;
    insert into private.workflow_input_context (organization_id, workflow_run_id, envelope)
    values (p_organization_id, v_run_id, p_input_envelope)
    on conflict (organization_id, workflow_run_id) do nothing;
    return v_run_id;
end;
$function$;

-- Existing completion enforces the active run, the step's lease and generation, and audit.
-- The output row and completion either both commit or both roll back.
create function public.complete_workflow_step_with_context(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_output_digest text,
    p_error_code text,
    p_output_ref text,
    p_resume_at timestamptz,
    p_output_envelope text
)
returns text
language plpgsql
security definer
set search_path = pg_catalog
as $function$
declare
    v_run_status text;
begin
    if p_status is distinct from 'completed' or p_output_digest is null
       or p_output_envelope is null or length(p_output_envelope) > 22100
       or p_output_envelope !~ '^v1\.[A-Za-z0-9_-]{1,32}\.[A-Za-z0-9_-]+$' then
        raise exception 'WORKFLOW_CONTEXT_OUTPUT_INVALID' using errcode = '22023';
    end if;
    v_run_status := public.complete_workflow_step(
        p_organization_id, p_workflow_run_id, p_node_id, p_lease_token, p_lease_generation,
        p_status, p_output_digest, p_error_code, p_output_ref, p_resume_at
    );
    insert into private.workflow_output_context
        (organization_id, workflow_run_id, node_id, lease_generation, envelope)
    values (p_organization_id, p_workflow_run_id, p_node_id, p_lease_generation, p_output_envelope);
    return v_run_status;
end;
$function$;

create function public.read_workflow_context(
    p_organization_id uuid, p_workflow_run_id uuid, p_node_id text
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog
as $function$
declare
    v_record jsonb;
begin
    if p_node_id is null then
        select jsonb_build_object(
            'run_key', r.idempotency_key_hash,
            'commitment', r.trigger_context_digest, 'envelope', c.envelope
        ) into v_record
        from public.workflow_runs r join private.workflow_input_context c
          on c.organization_id = r.organization_id and c.workflow_run_id = r.id
        where r.organization_id = p_organization_id and r.id = p_workflow_run_id;
    else
        select jsonb_build_object(
            'generation', s.lease_generation,
            'commitment', s.output_digest, 'envelope', c.envelope
        ) into v_record
        from public.workflow_step_runs s join private.workflow_output_context c
          on c.organization_id = s.organization_id and c.workflow_run_id = s.workflow_run_id
          and c.node_id = s.node_id and c.lease_generation = s.lease_generation
        where s.organization_id = p_organization_id and s.workflow_run_id = p_workflow_run_id
          and s.node_id = p_node_id and s.status = 'completed';
    end if;
    return v_record;
end;
$function$;

revoke all on function public.create_workflow_run_with_context(
    uuid, uuid, uuid, text, text, uuid, text, text, text, text
) from public, anon, authenticated, service_role;
revoke all on function public.complete_workflow_step_with_context(
    uuid, uuid, text, uuid, bigint, text, text, text, text, timestamptz, text
) from public, anon, authenticated, service_role;
revoke all on function public.read_workflow_context(uuid, uuid, text)
    from public, anon, authenticated, service_role;
grant execute on function public.create_workflow_run_with_context(
    uuid, uuid, uuid, text, text, uuid, text, text, text, text
) to service_role;
grant execute on function public.complete_workflow_step_with_context(
    uuid, uuid, text, uuid, bigint, text, text, text, text, timestamptz, text
) to service_role;
grant execute on function public.read_workflow_context(uuid, uuid, text) to service_role;

commit;
