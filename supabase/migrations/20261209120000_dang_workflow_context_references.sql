-- Durable references for workflow trigger context and step outputs.
-- This stores only digests and opaque references, never raw business payloads.

begin;

alter table public.workflow_runs
    add column trigger_context_digest text
        check (
            trigger_context_digest is null
            or trigger_context_digest ~ '^[0-9a-f]{64}$'
        );

alter table public.workflow_step_runs
    add column output_ref text
        check (
            output_ref is null
            or (length(output_ref) <= 512 and output_ref ~ '^[A-Za-z0-9][A-Za-z0-9._:/-]*$')
        );

create or replace function public.create_workflow_run_with_context(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_definition_version_id uuid,
    p_trigger_kind text,
    p_trigger_ref text,
    p_actor_user_id uuid,
    p_idempotency_key_hash text,
    p_trigger_fingerprint text,
    p_trigger_context_digest text
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run_id uuid;
begin
    if p_trigger_kind = 'event' and p_trigger_context_digest is null then
        raise exception 'WORKFLOW_EVENT_CONTEXT_DIGEST_REQUIRED'
            using errcode = '22023';
    end if;
    if p_trigger_context_digest is not null
       and p_trigger_context_digest !~ '^[0-9a-f]{64}$' then
        raise exception 'WORKFLOW_TRIGGER_CONTEXT_DIGEST_INVALID'
            using errcode = '22023';
    end if;

    v_run_id := public.create_workflow_run(
        p_organization_id,
        p_workflow_registry_id,
        p_definition_version_id,
        p_trigger_kind,
        p_trigger_ref,
        p_actor_user_id,
        p_idempotency_key_hash,
        p_trigger_fingerprint
    );

    update public.workflow_runs
       set trigger_context_digest = p_trigger_context_digest,
           updated_at = now()
     where organization_id = p_organization_id
       and id = v_run_id
       and (
           trigger_context_digest is null
           or trigger_context_digest is not distinct from p_trigger_context_digest
       );
    if not found then
        raise exception 'WORKFLOW_TRIGGER_CONTEXT_CONFLICT'
            using errcode = '23505';
    end if;

    return v_run_id;
end;
$function$;

create or replace function public.complete_workflow_step_with_ref(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_output_digest text,
    p_output_ref text,
    p_error_code text
)
returns text
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
begin
    if p_output_ref is not null
       and (
           length(p_output_ref) > 512
           or p_output_ref !~ '^[A-Za-z0-9][A-Za-z0-9._:/-]*$'
       ) then
        raise exception 'WORKFLOW_OUTPUT_REF_INVALID'
            using errcode = '22023';
    end if;

    update public.workflow_step_runs
       set output_ref = p_output_ref,
           updated_at = now()
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id
       and node_id = p_node_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > now();
    if not found then
        raise exception 'WORKFLOW_STEP_LEASE_STALE'
            using errcode = '55000';
    end if;

    return public.complete_workflow_step(
        p_organization_id,
        p_workflow_run_id,
        p_node_id,
        p_lease_token,
        p_lease_generation,
        p_status,
        p_output_digest,
        p_error_code
    );
end;
$function$;

revoke all on function public.create_workflow_run_with_context(
    uuid, uuid, uuid, text, text, uuid, text, text, text
) from public, anon, authenticated, service_role;
grant execute on function public.create_workflow_run_with_context(
    uuid, uuid, uuid, text, text, uuid, text, text, text
) to service_role;

revoke all on function public.complete_workflow_step_with_ref(
    uuid, uuid, text, uuid, bigint, text, text, text, text
) from public, anon, authenticated, service_role;
grant execute on function public.complete_workflow_step_with_ref(
    uuid, uuid, text, uuid, bigint, text, text, text, text
) to service_role;

commit;
