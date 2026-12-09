-- DANG durable workflow definitions and execution state.
-- Additive only: preserves workflow_registry.config and existing Harness/Outbox state.
begin;

create unique index if not exists workflow_registry_organization_id_id_uidx
    on public.workflow_registry (organization_id, id);

create table public.workflow_definition_versions (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null,
    workflow_registry_id uuid not null,
    version integer not null check (version > 0),
    definition jsonb not null check (
        jsonb_typeof(definition) = 'object'
        and octet_length(definition::text) <= 65536
        and definition ->> 'version' = version::text
        and definition ->> 'schema_version' = '1'
    ),
    definition_digest text not null check (definition_digest ~ '^[0-9a-f]{64}$'),
    created_by uuid references auth.users(id) on delete set null,
    created_at timestamptz not null default now(),
    unique (organization_id, workflow_registry_id, version),
    unique (organization_id, id),
    unique (organization_id, workflow_registry_id, id),
    foreign key (organization_id, workflow_registry_id)
        references public.workflow_registry (organization_id, id) on delete cascade,
    check (
        case when jsonb_typeof(definition -> 'nodes') = 'array'
             then jsonb_array_length(definition -> 'nodes') between 2 and 50
             else false end
    )
);

create table public.workflow_runs (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null,
    workflow_registry_id uuid not null,
    definition_version_id uuid not null,
    trigger_kind text not null check (trigger_kind in ('manual', 'event')),
    trigger_ref text check (
        trigger_ref is null or trigger_ref ~ '^[A-Za-z0-9._:/@+-]{1,160}$'
    ),
    actor_user_id uuid references auth.users(id) on delete set null,
    idempotency_key_hash text not null check (idempotency_key_hash ~ '^[0-9a-f]{64}$'),
    trigger_fingerprint text not null check (trigger_fingerprint ~ '^[0-9a-f]{64}$'),
    status text not null default 'queued' check (status in (
        'queued', 'running', 'waiting', 'completed', 'failed',
        'cancelled', 'unknown_outcome', 'quarantined'
    )),
    error_code text check (error_code is null or error_code ~ '^[A-Z0-9_]{1,96}$'),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    started_at timestamptz,
    finished_at timestamptz,
    unique (organization_id, id),
    unique (organization_id, idempotency_key_hash),
    foreign key (organization_id, workflow_registry_id)
        references public.workflow_registry (organization_id, id) on delete cascade,
    foreign key (organization_id, workflow_registry_id, definition_version_id)
        references public.workflow_definition_versions
            (organization_id, workflow_registry_id, id) on delete cascade
);

create table public.workflow_step_runs (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null,
    workflow_run_id uuid not null,
    node_id text not null check (node_id ~ '^[A-Za-z][A-Za-z0-9_-]{0,47}$'),
    node_kind text not null check (node_kind in (
        'condition', 'transform', 'agent.run', 'tool.execute', 'wait', 'terminal'
    )),
    depends_on jsonb not null default '[]'::jsonb
        check (jsonb_typeof(depends_on) = 'array'),
    status text not null default 'pending' check (status in (
        'pending', 'running', 'waiting', 'completed', 'failed',
        'cancelled', 'unknown_outcome', 'quarantined'
    )),
    attempt integer not null default 0 check (attempt >= 0),
    lease_token uuid,
    lease_generation bigint not null default 0 check (lease_generation >= 0),
    lease_expires_at timestamptz,
    output_digest text check (output_digest is null or output_digest ~ '^[0-9a-f]{64}
    error_code text check (error_code is null or error_code ~ '^[A-Z0-9_]{1,96}$'),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    started_at timestamptz,
    finished_at timestamptz,
    unique (workflow_run_id, node_id),
    foreign key (organization_id, workflow_run_id)
        references public.workflow_runs (organization_id, id) on delete cascade,
    check (
        (status = 'running' and lease_token is not null and lease_expires_at is not null)
        or (status <> 'running' and lease_token is null and lease_expires_at is null)
    )
);

create index workflow_runs_org_status_created_idx
    on public.workflow_runs (organization_id, status, created_at);
create index workflow_step_runs_claim_idx
    on public.workflow_step_runs (status, created_at);
create index workflow_step_runs_org_run_status_idx
    on public.workflow_step_runs (organization_id, workflow_run_id, status);

alter table public.workflow_definition_versions enable row level security;
alter table public.workflow_definition_versions force row level security;
alter table public.workflow_runs enable row level security;
alter table public.workflow_runs force row level security;
alter table public.workflow_step_runs enable row level security;
alter table public.workflow_step_runs force row level security;

create policy workflow_definition_versions_select_member
    on public.workflow_definition_versions for select to authenticated
    using (private.is_org_member(organization_id));
create policy workflow_runs_select_member
    on public.workflow_runs for select to authenticated
    using (private.is_org_member(organization_id));
create policy workflow_step_runs_select_member
    on public.workflow_step_runs for select to authenticated
    using (private.is_org_member(organization_id));

revoke all on public.workflow_definition_versions, public.workflow_runs,
    public.workflow_step_runs from public, anon, authenticated, service_role;
grant select on public.workflow_definition_versions, public.workflow_runs,
    public.workflow_step_runs to authenticated, service_role;

create or replace function public.create_workflow_definition_version(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_version integer,
    p_definition jsonb,
    p_definition_digest text,
    p_actor_user_id uuid
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_workflow_key text;
    v_existing_id uuid;
    v_existing_digest text;
    v_existing_definition jsonb;
    v_id uuid;
begin
    if p_organization_id is null or p_workflow_registry_id is null
       or p_actor_user_id is null or p_version is null or p_version < 1
       or p_definition is null or jsonb_typeof(p_definition) <> 'object'
       or octet_length(p_definition::text) > 65536
       or p_definition ->> 'version' is distinct from p_version::text
       or p_definition ->> 'schema_version' is distinct from '1'
       or p_definition_digest is null
       or p_definition_digest !~ '^[0-9a-f]{64}$' then
        raise exception 'WORKFLOW_DEFINITION_INVALID' using errcode = '22023';
    end if;
    if jsonb_typeof(p_definition -> 'nodes') is distinct from 'array' then
        raise exception 'WORKFLOW_DEFINITION_NODES_INVALID' using errcode = '22023';
    end if;
    if jsonb_array_length(p_definition -> 'nodes') not between 2 and 50 then
        raise exception 'WORKFLOW_DEFINITION_NODE_COUNT_INVALID' using errcode = '22023';
    end if;

    select workflow_key into v_workflow_key
      from public.workflow_registry
     where organization_id = p_organization_id and id = p_workflow_registry_id
     for share;
    if not found then
        raise exception 'WORKFLOW_NOT_FOUND' using errcode = 'P0002';
    end if;
    if p_definition ->> 'workflow_key' is distinct from v_workflow_key then
        raise exception 'WORKFLOW_DEFINITION_KEY_MISMATCH' using errcode = '22023';
    end if;
    if not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin')
    ) then
        raise exception 'WORKFLOW_DEFINITION_FORBIDDEN' using errcode = '42501';
    end if;

    select id, definition_digest, definition
      into v_existing_id, v_existing_digest, v_existing_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id
       and workflow_registry_id = p_workflow_registry_id and version = p_version
     for update;
    if found then
        if v_existing_digest is distinct from p_definition_digest
           or v_existing_definition is distinct from p_definition then
            raise exception 'WORKFLOW_VERSION_IMMUTABLE' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.workflow_definition_versions (
        organization_id, workflow_registry_id, version,
        definition, definition_digest, created_by
    ) values (
        p_organization_id, p_workflow_registry_id, p_version,
        p_definition, p_definition_digest, p_actor_user_id
    )
    on conflict (organization_id, workflow_registry_id, version) do nothing
    returning id into v_id;

    if v_id is null then
        select id, definition_digest, definition
          into v_existing_id, v_existing_digest, v_existing_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id
           and workflow_registry_id = p_workflow_registry_id and version = p_version
         for update;
        if v_existing_digest is distinct from p_definition_digest
           or v_existing_definition is distinct from p_definition then
            raise exception 'WORKFLOW_VERSION_IMMUTABLE' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.definition.created',
        'workflow', v_workflow_key, 'success',
        jsonb_build_object('workflow_key', v_workflow_key, 'definition_version', p_version)
    );
    return v_id;
end;
$function$;

create or replace function public.create_workflow_run(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_definition_version_id uuid,
    p_trigger_kind text,
    p_trigger_ref text,
    p_actor_user_id uuid,
    p_idempotency_key_hash text,
    p_trigger_fingerprint text
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_workflow_key text;
    v_enabled boolean;
    v_roles text[];
    v_definition jsonb;
    v_existing_id uuid;
    v_existing_registry_id uuid;
    v_existing_definition_id uuid;
    v_existing_fingerprint text;
    v_run_id uuid;
    v_node jsonb;
begin
    if p_organization_id is null or p_workflow_registry_id is null
       or p_definition_version_id is null
       or p_trigger_kind is null or p_trigger_kind not in ('manual', 'event')
       or p_idempotency_key_hash is null
       or p_idempotency_key_hash !~ '^[0-9a-f]{64}$'
       or p_trigger_fingerprint is null
       or p_trigger_fingerprint !~ '^[0-9a-f]{64}$'
       or (p_trigger_ref is not null
           and p_trigger_ref !~ '^[A-Za-z0-9._:/@+-]{1,160}$') then
        raise exception 'WORKFLOW_RUN_INPUT_INVALID' using errcode = '22023';
    end if;

    select workflow_key, is_enabled, required_roles
      into v_workflow_key, v_enabled, v_roles
      from public.workflow_registry
     where organization_id = p_organization_id and id = p_workflow_registry_id
     for share;
    if not found or not v_enabled then
        raise exception 'WORKFLOW_NOT_ENABLED' using errcode = '42501';
    end if;

    select definition into v_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id
       and workflow_registry_id = p_workflow_registry_id
       and id = p_definition_version_id;
    if not found then
        raise exception 'WORKFLOW_DEFINITION_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_definition ->> 'trigger' is distinct from p_trigger_kind then
        raise exception 'WORKFLOW_TRIGGER_KIND_MISMATCH' using errcode = '22023';
    end if;

    if p_actor_user_id is not null and not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id and m.status = 'active'
           and (p_trigger_kind <> 'manual' or m.role = any(v_roles))
    ) then
        raise exception 'WORKFLOW_RUN_FORBIDDEN' using errcode = '42501';
    end if;
    if p_trigger_kind = 'manual' and p_actor_user_id is null then
        raise exception 'WORKFLOW_ACTOR_REQUIRED' using errcode = '42501';
    end if;

    select id, workflow_registry_id, definition_version_id, trigger_fingerprint
      into v_existing_id, v_existing_registry_id, v_existing_definition_id, v_existing_fingerprint
      from public.workflow_runs
     where organization_id = p_organization_id
       and idempotency_key_hash = p_idempotency_key_hash;
    if found then
        if v_existing_registry_id is distinct from p_workflow_registry_id
           or v_existing_definition_id is distinct from p_definition_version_id
           or v_existing_fingerprint is distinct from p_trigger_fingerprint then
            raise exception 'WORKFLOW_IDEMPOTENCY_CONFLICT' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.workflow_runs (
        organization_id, workflow_registry_id, definition_version_id,
        trigger_kind, trigger_ref, actor_user_id, idempotency_key_hash, trigger_fingerprint
    ) values (
        p_organization_id, p_workflow_registry_id, p_definition_version_id,
        p_trigger_kind, p_trigger_ref, p_actor_user_id, p_idempotency_key_hash,
        p_trigger_fingerprint
    )
    on conflict (organization_id, idempotency_key_hash) do nothing
    returning id into v_run_id;

    if v_run_id is null then
        select id, workflow_registry_id, definition_version_id, trigger_fingerprint
          into v_existing_id, v_existing_registry_id, v_existing_definition_id, v_existing_fingerprint
          from public.workflow_runs
         where organization_id = p_organization_id
           and idempotency_key_hash = p_idempotency_key_hash;
        if v_existing_registry_id is distinct from p_workflow_registry_id
           or v_existing_definition_id is distinct from p_definition_version_id
           or v_existing_fingerprint is distinct from p_trigger_fingerprint then
            raise exception 'WORKFLOW_IDEMPOTENCY_CONFLICT' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    for v_node in select value from jsonb_array_elements(v_definition -> 'nodes')
    loop
        if v_node ->> 'node_id' is null
           or coalesce(v_node ->> 'kind', '') not in (
               'condition', 'transform', 'agent.run', 'tool.execute', 'wait', 'terminal'
           )
           or jsonb_typeof(coalesce(v_node -> 'depends_on', '[]'::jsonb)) <> 'array' then
            raise exception 'WORKFLOW_DEFINITION_NODE_INVALID' using errcode = '22023';
        end if;
        insert into public.workflow_step_runs (
            organization_id, workflow_run_id, node_id, node_kind, depends_on
        ) values (
            p_organization_id, v_run_id, v_node ->> 'node_id',
            v_node ->> 'kind', coalesce(v_node -> 'depends_on', '[]'::jsonb)
        );
    end loop;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.admitted',
        'workflow_run', v_run_id::text, 'success',
        jsonb_build_object('workflow_key', v_workflow_key, 'status', 'queued')
    );
    return v_run_id;
end;
$function$;

create or replace function public.claim_workflow_step(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_seconds integer default 60
)
returns table (lease_generation bigint, attempt integer, lease_expires_at timestamptz)
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
    v_step public.workflow_step_runs%rowtype;
    v_definition jsonb;
    v_node jsonb;
begin
    if p_organization_id is null or p_workflow_run_id is null
       or p_node_id is null or p_lease_token is null
       or p_lease_seconds is null or p_lease_seconds not between 5 and 300 then
        raise exception 'WORKFLOW_CLAIM_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('queued', 'running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_CLAIMABLE' using errcode = '55000';
    end if;

    select definition into v_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id and id = v_run.definition_version_id;
    select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
     where value ->> 'node_id' = p_node_id;
    if not found then
        raise exception 'WORKFLOW_NODE_NOT_FOUND' using errcode = 'P0002';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found then
        raise exception 'WORKFLOW_STEP_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_step.status = 'running' then
        raise exception 'WORKFLOW_STEP_LEASE_REQUIRES_RECONCILIATION' using errcode = '55000';
    end if;
    if v_step.status <> 'pending' then
        raise exception 'WORKFLOW_STEP_NOT_READY' using errcode = '55000';
    end if;

    if exists (
        select 1
          from jsonb_array_elements(coalesce(v_node -> 'depends_on', '[]'::jsonb)) dependency
         where not exists (
            select 1 from public.workflow_step_runs dependency_run
             where dependency_run.organization_id = p_organization_id
               and dependency_run.workflow_run_id = p_workflow_run_id
               and dependency_run.node_id = dependency.value #>> '{}'
               and dependency_run.status = 'completed'
         )
    ) then
        raise exception 'WORKFLOW_STEP_DEPENDENCIES_NOT_READY' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'running', attempt = v_step.attempt + 1,
           lease_token = p_lease_token,
           lease_generation = v_step.lease_generation + 1,
           lease_expires_at = now() + make_interval(secs => p_lease_seconds),
           started_at = coalesce(started_at, now()), updated_at = now()
     where id = v_step.id
     returning * into v_step;

    update public.workflow_runs
       set status = 'running', started_at = coalesce(started_at, now()), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id, 'workflow.step.started',
        'workflow_step', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'node_id', p_node_id)
    );
    return query select v_step.lease_generation, v_step.attempt, v_step.lease_expires_at;
end;
$function$;

create or replace function public.complete_workflow_step(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_output_digest text default null,
    p_error_code text default null,
    p_output_ref text default null
)
returns text
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
    v_step public.workflow_step_runs%rowtype;
    v_definition jsonb;
    v_node jsonb;
    v_run_status text;
begin
    if p_status is null or p_status not in (
           'completed', 'failed', 'waiting', 'unknown_outcome', 'quarantined'
       )
       or p_organization_id is null or p_workflow_run_id is null or p_node_id is null
       or p_lease_token is null or p_lease_generation is null
       or (p_output_digest is not null and p_output_digest !~ '^[0-9a-f]{64}
           and (p_error_code is null or p_error_code !~ '^[A-Z0-9_]{1,96}$')) then
        raise exception 'WORKFLOW_COMPLETION_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_ACTIVE' using errcode = '55000';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found or v_step.status <> 'running'
       or v_step.lease_token <> p_lease_token
       or v_step.lease_generation <> p_lease_generation
       or v_step.lease_expires_at <= now() then
        raise exception 'WORKFLOW_STEP_LEASE_STALE' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = p_status, output_digest = p_output_digest,
           output_ref = p_output_ref, error_code = p_error_code,
           lease_token = null, lease_expires_at = null,
           finished_at = case when p_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = v_step.id;

    if p_status = 'failed' then
        v_run_status := 'failed';
    elsif p_status = 'unknown_outcome' then
        v_run_status := 'unknown_outcome';
    elsif p_status = 'quarantined' then
        v_run_status := 'quarantined';
    elsif p_status = 'waiting' then
        v_run_status := 'waiting';
    else
        select definition into v_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id and id = v_run.definition_version_id;
        select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
         where value ->> 'node_id' = p_node_id;
        if v_node ->> 'kind' = 'terminal'
           and v_node -> 'config' ->> 'outcome' = 'failure' then
            v_run_status := 'failed';
        elsif not exists (
            select 1 from public.workflow_step_runs s
             where s.organization_id = p_organization_id
               and s.workflow_run_id = p_workflow_run_id and s.status <> 'completed'
        ) then
            v_run_status := 'completed';
        else
            v_run_status := 'running';
        end if;
    end if;

    update public.workflow_runs
       set status = v_run_status,
           error_code = case when v_run_status in (
               'failed', 'unknown_outcome', 'quarantined'
           ) then p_error_code else null end,
           finished_at = case when v_run_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id,
        case when p_status = 'completed' then 'workflow.step.completed'
             when p_status = 'failed' then 'workflow.step.failed'
             else 'workflow.step.' || p_status end,
        'workflow_step', p_workflow_run_id::text,
        case when p_status in ('failed', 'unknown_outcome', 'quarantined')
             then 'failure' else 'success' end,
        jsonb_build_object(
            'run_id', p_workflow_run_id::text, 'node_id', p_node_id,
            'status', p_status, 'error_code', p_error_code
        )
    );

    if v_run_status in ('completed', 'failed', 'unknown_outcome', 'quarantined') then
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
        ) values (
            p_organization_id, v_run.actor_user_id,
            case when v_run_status = 'completed' then 'workflow.run.completed'
                 when v_run_status = 'failed' then 'workflow.run.failed'
                 when v_run_status = 'quarantined' then 'workflow.run.quarantined'
                 else 'workflow.run.unknown_outcome' end,
            'workflow_run', p_workflow_run_id::text,
            case when v_run_status = 'completed' then 'success' else 'failure' end,
            jsonb_build_object('run_id', p_workflow_run_id::text, 'status', v_run_status)
        );
    end if;
    return v_run_status;
end;
$function$;

create or replace function public.cancel_workflow_run(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_actor_user_id uuid
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
begin
    if p_actor_user_id is null or not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'WORKFLOW_CANCEL_FORBIDDEN' using errcode = '42501';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found then
        raise exception 'WORKFLOW_RUN_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_run.status in ('completed', 'failed', 'cancelled', 'unknown_outcome', 'quarantined') then
        return false;
    end if;
    if exists (
        select 1 from public.workflow_step_runs s
         where s.organization_id = p_organization_id
           and s.workflow_run_id = p_workflow_run_id and s.status = 'running'
    ) then
        raise exception 'WORKFLOW_CANCEL_REQUIRES_COOPERATIVE_STOP' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and status in ('pending', 'waiting');
    update public.workflow_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.cancelled',
        'workflow_run', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'status', 'cancelled')
    );
    return true;
end;
$function$;

revoke all on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    from public, anon, authenticated, service_role;
revoke all on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    from public, anon, authenticated, service_role;
revoke all on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.cancel_workflow_run(uuid, uuid, uuid)
    from public, anon, authenticated, service_role;

grant execute on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    to service_role;
grant execute on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    to service_role;
grant execute on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    to service_role;
grant execute on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    to service_role;
grant execute on function public.cancel_workflow_run(uuid, uuid, uuid)
    to service_role;

commit;
),
    output_ref text check (output_ref is null or output_ref ~ '^[A-Za-z0-9._:/-]{1,512}
    error_code text check (error_code is null or error_code ~ '^[A-Z0-9_]{1,96}$'),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    started_at timestamptz,
    finished_at timestamptz,
    unique (workflow_run_id, node_id),
    foreign key (organization_id, workflow_run_id)
        references public.workflow_runs (organization_id, id) on delete cascade,
    check (
        (status = 'running' and lease_token is not null and lease_expires_at is not null)
        or (status <> 'running' and lease_token is null and lease_expires_at is null)
    )
);

create index workflow_runs_org_status_created_idx
    on public.workflow_runs (organization_id, status, created_at);
create index workflow_step_runs_claim_idx
    on public.workflow_step_runs (status, created_at);
create index workflow_step_runs_org_run_status_idx
    on public.workflow_step_runs (organization_id, workflow_run_id, status);

alter table public.workflow_definition_versions enable row level security;
alter table public.workflow_definition_versions force row level security;
alter table public.workflow_runs enable row level security;
alter table public.workflow_runs force row level security;
alter table public.workflow_step_runs enable row level security;
alter table public.workflow_step_runs force row level security;

create policy workflow_definition_versions_select_member
    on public.workflow_definition_versions for select to authenticated
    using (private.is_org_member(organization_id));
create policy workflow_runs_select_member
    on public.workflow_runs for select to authenticated
    using (private.is_org_member(organization_id));
create policy workflow_step_runs_select_member
    on public.workflow_step_runs for select to authenticated
    using (private.is_org_member(organization_id));

revoke all on public.workflow_definition_versions, public.workflow_runs,
    public.workflow_step_runs from public, anon, authenticated, service_role;
grant select on public.workflow_definition_versions, public.workflow_runs,
    public.workflow_step_runs to authenticated, service_role;

create or replace function public.create_workflow_definition_version(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_version integer,
    p_definition jsonb,
    p_definition_digest text,
    p_actor_user_id uuid
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_workflow_key text;
    v_existing_id uuid;
    v_existing_digest text;
    v_existing_definition jsonb;
    v_id uuid;
begin
    if p_organization_id is null or p_workflow_registry_id is null
       or p_actor_user_id is null or p_version is null or p_version < 1
       or p_definition is null or jsonb_typeof(p_definition) <> 'object'
       or octet_length(p_definition::text) > 65536
       or p_definition ->> 'version' is distinct from p_version::text
       or p_definition ->> 'schema_version' is distinct from '1'
       or p_definition_digest is null
       or p_definition_digest !~ '^[0-9a-f]{64}$' then
        raise exception 'WORKFLOW_DEFINITION_INVALID' using errcode = '22023';
    end if;
    if jsonb_typeof(p_definition -> 'nodes') is distinct from 'array' then
        raise exception 'WORKFLOW_DEFINITION_NODES_INVALID' using errcode = '22023';
    end if;
    if jsonb_array_length(p_definition -> 'nodes') not between 2 and 50 then
        raise exception 'WORKFLOW_DEFINITION_NODE_COUNT_INVALID' using errcode = '22023';
    end if;

    select workflow_key into v_workflow_key
      from public.workflow_registry
     where organization_id = p_organization_id and id = p_workflow_registry_id
     for share;
    if not found then
        raise exception 'WORKFLOW_NOT_FOUND' using errcode = 'P0002';
    end if;
    if p_definition ->> 'workflow_key' is distinct from v_workflow_key then
        raise exception 'WORKFLOW_DEFINITION_KEY_MISMATCH' using errcode = '22023';
    end if;
    if not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin')
    ) then
        raise exception 'WORKFLOW_DEFINITION_FORBIDDEN' using errcode = '42501';
    end if;

    select id, definition_digest, definition
      into v_existing_id, v_existing_digest, v_existing_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id
       and workflow_registry_id = p_workflow_registry_id and version = p_version
     for update;
    if found then
        if v_existing_digest is distinct from p_definition_digest
           or v_existing_definition is distinct from p_definition then
            raise exception 'WORKFLOW_VERSION_IMMUTABLE' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.workflow_definition_versions (
        organization_id, workflow_registry_id, version,
        definition, definition_digest, created_by
    ) values (
        p_organization_id, p_workflow_registry_id, p_version,
        p_definition, p_definition_digest, p_actor_user_id
    )
    on conflict (organization_id, workflow_registry_id, version) do nothing
    returning id into v_id;

    if v_id is null then
        select id, definition_digest, definition
          into v_existing_id, v_existing_digest, v_existing_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id
           and workflow_registry_id = p_workflow_registry_id and version = p_version
         for update;
        if v_existing_digest is distinct from p_definition_digest
           or v_existing_definition is distinct from p_definition then
            raise exception 'WORKFLOW_VERSION_IMMUTABLE' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.definition.created',
        'workflow', v_workflow_key, 'success',
        jsonb_build_object('workflow_key', v_workflow_key, 'definition_version', p_version)
    );
    return v_id;
end;
$function$;

create or replace function public.create_workflow_run(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_definition_version_id uuid,
    p_trigger_kind text,
    p_trigger_ref text,
    p_actor_user_id uuid,
    p_idempotency_key_hash text,
    p_trigger_fingerprint text
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_workflow_key text;
    v_enabled boolean;
    v_roles text[];
    v_definition jsonb;
    v_existing_id uuid;
    v_existing_registry_id uuid;
    v_existing_definition_id uuid;
    v_existing_fingerprint text;
    v_run_id uuid;
    v_node jsonb;
begin
    if p_organization_id is null or p_workflow_registry_id is null
       or p_definition_version_id is null
       or p_trigger_kind is null or p_trigger_kind not in ('manual', 'event')
       or p_idempotency_key_hash is null
       or p_idempotency_key_hash !~ '^[0-9a-f]{64}$'
       or p_trigger_fingerprint is null
       or p_trigger_fingerprint !~ '^[0-9a-f]{64}$'
       or (p_trigger_ref is not null
           and p_trigger_ref !~ '^[A-Za-z0-9._:/@+-]{1,160}$') then
        raise exception 'WORKFLOW_RUN_INPUT_INVALID' using errcode = '22023';
    end if;

    select workflow_key, is_enabled, required_roles
      into v_workflow_key, v_enabled, v_roles
      from public.workflow_registry
     where organization_id = p_organization_id and id = p_workflow_registry_id
     for share;
    if not found or not v_enabled then
        raise exception 'WORKFLOW_NOT_ENABLED' using errcode = '42501';
    end if;

    select definition into v_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id
       and workflow_registry_id = p_workflow_registry_id
       and id = p_definition_version_id;
    if not found then
        raise exception 'WORKFLOW_DEFINITION_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_definition ->> 'trigger' is distinct from p_trigger_kind then
        raise exception 'WORKFLOW_TRIGGER_KIND_MISMATCH' using errcode = '22023';
    end if;

    if p_actor_user_id is not null and not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id and m.status = 'active'
           and (p_trigger_kind <> 'manual' or m.role = any(v_roles))
    ) then
        raise exception 'WORKFLOW_RUN_FORBIDDEN' using errcode = '42501';
    end if;
    if p_trigger_kind = 'manual' and p_actor_user_id is null then
        raise exception 'WORKFLOW_ACTOR_REQUIRED' using errcode = '42501';
    end if;

    select id, workflow_registry_id, definition_version_id, trigger_fingerprint
      into v_existing_id, v_existing_registry_id, v_existing_definition_id, v_existing_fingerprint
      from public.workflow_runs
     where organization_id = p_organization_id
       and idempotency_key_hash = p_idempotency_key_hash;
    if found then
        if v_existing_registry_id is distinct from p_workflow_registry_id
           or v_existing_definition_id is distinct from p_definition_version_id
           or v_existing_fingerprint is distinct from p_trigger_fingerprint then
            raise exception 'WORKFLOW_IDEMPOTENCY_CONFLICT' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.workflow_runs (
        organization_id, workflow_registry_id, definition_version_id,
        trigger_kind, trigger_ref, actor_user_id, idempotency_key_hash, trigger_fingerprint
    ) values (
        p_organization_id, p_workflow_registry_id, p_definition_version_id,
        p_trigger_kind, p_trigger_ref, p_actor_user_id, p_idempotency_key_hash,
        p_trigger_fingerprint
    )
    on conflict (organization_id, idempotency_key_hash) do nothing
    returning id into v_run_id;

    if v_run_id is null then
        select id, workflow_registry_id, definition_version_id, trigger_fingerprint
          into v_existing_id, v_existing_registry_id, v_existing_definition_id, v_existing_fingerprint
          from public.workflow_runs
         where organization_id = p_organization_id
           and idempotency_key_hash = p_idempotency_key_hash;
        if v_existing_registry_id is distinct from p_workflow_registry_id
           or v_existing_definition_id is distinct from p_definition_version_id
           or v_existing_fingerprint is distinct from p_trigger_fingerprint then
            raise exception 'WORKFLOW_IDEMPOTENCY_CONFLICT' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    for v_node in select value from jsonb_array_elements(v_definition -> 'nodes')
    loop
        if v_node ->> 'node_id' is null
           or coalesce(v_node ->> 'kind', '') not in (
               'condition', 'transform', 'agent.run', 'tool.execute', 'wait', 'terminal'
           )
           or jsonb_typeof(coalesce(v_node -> 'depends_on', '[]'::jsonb)) <> 'array' then
            raise exception 'WORKFLOW_DEFINITION_NODE_INVALID' using errcode = '22023';
        end if;
        insert into public.workflow_step_runs (
            organization_id, workflow_run_id, node_id, node_kind, depends_on
        ) values (
            p_organization_id, v_run_id, v_node ->> 'node_id',
            v_node ->> 'kind', coalesce(v_node -> 'depends_on', '[]'::jsonb)
        );
    end loop;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.admitted',
        'workflow_run', v_run_id::text, 'success',
        jsonb_build_object('workflow_key', v_workflow_key, 'status', 'queued')
    );
    return v_run_id;
end;
$function$;

create or replace function public.claim_workflow_step(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_seconds integer default 60
)
returns table (lease_generation bigint, attempt integer, lease_expires_at timestamptz)
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
    v_step public.workflow_step_runs%rowtype;
    v_definition jsonb;
    v_node jsonb;
begin
    if p_organization_id is null or p_workflow_run_id is null
       or p_node_id is null or p_lease_token is null
       or p_lease_seconds is null or p_lease_seconds not between 5 and 300 then
        raise exception 'WORKFLOW_CLAIM_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('queued', 'running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_CLAIMABLE' using errcode = '55000';
    end if;

    select definition into v_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id and id = v_run.definition_version_id;
    select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
     where value ->> 'node_id' = p_node_id;
    if not found then
        raise exception 'WORKFLOW_NODE_NOT_FOUND' using errcode = 'P0002';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found then
        raise exception 'WORKFLOW_STEP_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_step.status = 'running' then
        raise exception 'WORKFLOW_STEP_LEASE_REQUIRES_RECONCILIATION' using errcode = '55000';
    end if;
    if v_step.status <> 'pending' then
        raise exception 'WORKFLOW_STEP_NOT_READY' using errcode = '55000';
    end if;

    if exists (
        select 1
          from jsonb_array_elements(coalesce(v_node -> 'depends_on', '[]'::jsonb)) dependency
         where not exists (
            select 1 from public.workflow_step_runs dependency_run
             where dependency_run.organization_id = p_organization_id
               and dependency_run.workflow_run_id = p_workflow_run_id
               and dependency_run.node_id = dependency.value #>> '{}'
               and dependency_run.status = 'completed'
         )
    ) then
        raise exception 'WORKFLOW_STEP_DEPENDENCIES_NOT_READY' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'running', attempt = v_step.attempt + 1,
           lease_token = p_lease_token,
           lease_generation = v_step.lease_generation + 1,
           lease_expires_at = now() + make_interval(secs => p_lease_seconds),
           started_at = coalesce(started_at, now()), updated_at = now()
     where id = v_step.id
     returning * into v_step;

    update public.workflow_runs
       set status = 'running', started_at = coalesce(started_at, now()), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id, 'workflow.step.started',
        'workflow_step', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'node_id', p_node_id)
    );
    return query select v_step.lease_generation, v_step.attempt, v_step.lease_expires_at;
end;
$function$;

create or replace function public.complete_workflow_step(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_output_digest text default null,
    p_error_code text default null,
    p_output_ref text default null
)
returns text
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
    v_step public.workflow_step_runs%rowtype;
    v_definition jsonb;
    v_node jsonb;
    v_run_status text;
begin
    if p_status is null or p_status not in (
           'completed', 'failed', 'waiting', 'unknown_outcome', 'quarantined'
       )
       or p_organization_id is null or p_workflow_run_id is null or p_node_id is null
       or p_lease_token is null or p_lease_generation is null
       or (p_output_digest is not null and p_output_digest !~ '^[0-9a-f]{64}$')
       or (p_status in ('failed', 'unknown_outcome', 'quarantined')
           and (p_error_code is null or p_error_code !~ '^[A-Z0-9_]{1,96}$')) then
        raise exception 'WORKFLOW_COMPLETION_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_ACTIVE' using errcode = '55000';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found or v_step.status <> 'running'
       or v_step.lease_token <> p_lease_token
       or v_step.lease_generation <> p_lease_generation
       or v_step.lease_expires_at <= now() then
        raise exception 'WORKFLOW_STEP_LEASE_STALE' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = p_status, output_digest = p_output_digest,
           output_ref = p_output_ref, error_code = p_error_code,
           lease_token = null, lease_expires_at = null,
           finished_at = case when p_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = v_step.id;

    if p_status = 'failed' then
        v_run_status := 'failed';
    elsif p_status = 'unknown_outcome' then
        v_run_status := 'unknown_outcome';
    elsif p_status = 'quarantined' then
        v_run_status := 'quarantined';
    elsif p_status = 'waiting' then
        v_run_status := 'waiting';
    else
        select definition into v_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id and id = v_run.definition_version_id;
        select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
         where value ->> 'node_id' = p_node_id;
        if v_node ->> 'kind' = 'terminal'
           and v_node -> 'config' ->> 'outcome' = 'failure' then
            v_run_status := 'failed';
        elsif not exists (
            select 1 from public.workflow_step_runs s
             where s.organization_id = p_organization_id
               and s.workflow_run_id = p_workflow_run_id and s.status <> 'completed'
        ) then
            v_run_status := 'completed';
        else
            v_run_status := 'running';
        end if;
    end if;

    update public.workflow_runs
       set status = v_run_status,
           error_code = case when v_run_status in (
               'failed', 'unknown_outcome', 'quarantined'
           ) then p_error_code else null end,
           finished_at = case when v_run_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id,
        case when p_status = 'completed' then 'workflow.step.completed'
             when p_status = 'failed' then 'workflow.step.failed'
             else 'workflow.step.' || p_status end,
        'workflow_step', p_workflow_run_id::text,
        case when p_status in ('failed', 'unknown_outcome', 'quarantined')
             then 'failure' else 'success' end,
        jsonb_build_object(
            'run_id', p_workflow_run_id::text, 'node_id', p_node_id,
            'status', p_status, 'error_code', p_error_code
        )
    );

    if v_run_status in ('completed', 'failed', 'unknown_outcome', 'quarantined') then
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
        ) values (
            p_organization_id, v_run.actor_user_id,
            case when v_run_status = 'completed' then 'workflow.run.completed'
                 when v_run_status = 'failed' then 'workflow.run.failed'
                 when v_run_status = 'quarantined' then 'workflow.run.quarantined'
                 else 'workflow.run.unknown_outcome' end,
            'workflow_run', p_workflow_run_id::text,
            case when v_run_status = 'completed' then 'success' else 'failure' end,
            jsonb_build_object('run_id', p_workflow_run_id::text, 'status', v_run_status)
        );
    end if;
    return v_run_status;
end;
$function$;

create or replace function public.cancel_workflow_run(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_actor_user_id uuid
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
begin
    if p_actor_user_id is null or not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'WORKFLOW_CANCEL_FORBIDDEN' using errcode = '42501';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found then
        raise exception 'WORKFLOW_RUN_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_run.status in ('completed', 'failed', 'cancelled', 'unknown_outcome', 'quarantined') then
        return false;
    end if;
    if exists (
        select 1 from public.workflow_step_runs s
         where s.organization_id = p_organization_id
           and s.workflow_run_id = p_workflow_run_id and s.status = 'running'
    ) then
        raise exception 'WORKFLOW_CANCEL_REQUIRES_COOPERATIVE_STOP' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and status in ('pending', 'waiting');
    update public.workflow_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.cancelled',
        'workflow_run', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'status', 'cancelled')
    );
    return true;
end;
$function$;

revoke all on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    from public, anon, authenticated, service_role;
revoke all on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    from public, anon, authenticated, service_role;
revoke all on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.cancel_workflow_run(uuid, uuid, uuid)
    from public, anon, authenticated, service_role;

grant execute on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    to service_role;
grant execute on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    to service_role;
grant execute on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    to service_role;
grant execute on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    to service_role;
grant execute on function public.cancel_workflow_run(uuid, uuid, uuid)
    to service_role;

commit;
),
    error_code text check (error_code is null or error_code ~ '^[A-Z0-9_]{1,96}$'),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    started_at timestamptz,
    finished_at timestamptz,
    unique (workflow_run_id, node_id),
    foreign key (organization_id, workflow_run_id)
        references public.workflow_runs (organization_id, id) on delete cascade,
    check (
        (status = 'running' and lease_token is not null and lease_expires_at is not null)
        or (status <> 'running' and lease_token is null and lease_expires_at is null)
    )
);

create index workflow_runs_org_status_created_idx
    on public.workflow_runs (organization_id, status, created_at);
create index workflow_step_runs_claim_idx
    on public.workflow_step_runs (status, created_at);
create index workflow_step_runs_org_run_status_idx
    on public.workflow_step_runs (organization_id, workflow_run_id, status);

alter table public.workflow_definition_versions enable row level security;
alter table public.workflow_definition_versions force row level security;
alter table public.workflow_runs enable row level security;
alter table public.workflow_runs force row level security;
alter table public.workflow_step_runs enable row level security;
alter table public.workflow_step_runs force row level security;

create policy workflow_definition_versions_select_member
    on public.workflow_definition_versions for select to authenticated
    using (private.is_org_member(organization_id));
create policy workflow_runs_select_member
    on public.workflow_runs for select to authenticated
    using (private.is_org_member(organization_id));
create policy workflow_step_runs_select_member
    on public.workflow_step_runs for select to authenticated
    using (private.is_org_member(organization_id));

revoke all on public.workflow_definition_versions, public.workflow_runs,
    public.workflow_step_runs from public, anon, authenticated, service_role;
grant select on public.workflow_definition_versions, public.workflow_runs,
    public.workflow_step_runs to authenticated, service_role;

create or replace function public.create_workflow_definition_version(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_version integer,
    p_definition jsonb,
    p_definition_digest text,
    p_actor_user_id uuid
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_workflow_key text;
    v_existing_id uuid;
    v_existing_digest text;
    v_existing_definition jsonb;
    v_id uuid;
begin
    if p_organization_id is null or p_workflow_registry_id is null
       or p_actor_user_id is null or p_version is null or p_version < 1
       or p_definition is null or jsonb_typeof(p_definition) <> 'object'
       or octet_length(p_definition::text) > 65536
       or p_definition ->> 'version' is distinct from p_version::text
       or p_definition ->> 'schema_version' is distinct from '1'
       or p_definition_digest is null
       or p_definition_digest !~ '^[0-9a-f]{64}$' then
        raise exception 'WORKFLOW_DEFINITION_INVALID' using errcode = '22023';
    end if;
    if jsonb_typeof(p_definition -> 'nodes') is distinct from 'array' then
        raise exception 'WORKFLOW_DEFINITION_NODES_INVALID' using errcode = '22023';
    end if;
    if jsonb_array_length(p_definition -> 'nodes') not between 2 and 50 then
        raise exception 'WORKFLOW_DEFINITION_NODE_COUNT_INVALID' using errcode = '22023';
    end if;

    select workflow_key into v_workflow_key
      from public.workflow_registry
     where organization_id = p_organization_id and id = p_workflow_registry_id
     for share;
    if not found then
        raise exception 'WORKFLOW_NOT_FOUND' using errcode = 'P0002';
    end if;
    if p_definition ->> 'workflow_key' is distinct from v_workflow_key then
        raise exception 'WORKFLOW_DEFINITION_KEY_MISMATCH' using errcode = '22023';
    end if;
    if not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin')
    ) then
        raise exception 'WORKFLOW_DEFINITION_FORBIDDEN' using errcode = '42501';
    end if;

    select id, definition_digest, definition
      into v_existing_id, v_existing_digest, v_existing_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id
       and workflow_registry_id = p_workflow_registry_id and version = p_version
     for update;
    if found then
        if v_existing_digest is distinct from p_definition_digest
           or v_existing_definition is distinct from p_definition then
            raise exception 'WORKFLOW_VERSION_IMMUTABLE' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.workflow_definition_versions (
        organization_id, workflow_registry_id, version,
        definition, definition_digest, created_by
    ) values (
        p_organization_id, p_workflow_registry_id, p_version,
        p_definition, p_definition_digest, p_actor_user_id
    )
    on conflict (organization_id, workflow_registry_id, version) do nothing
    returning id into v_id;

    if v_id is null then
        select id, definition_digest, definition
          into v_existing_id, v_existing_digest, v_existing_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id
           and workflow_registry_id = p_workflow_registry_id and version = p_version
         for update;
        if v_existing_digest is distinct from p_definition_digest
           or v_existing_definition is distinct from p_definition then
            raise exception 'WORKFLOW_VERSION_IMMUTABLE' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.definition.created',
        'workflow', v_workflow_key, 'success',
        jsonb_build_object('workflow_key', v_workflow_key, 'definition_version', p_version)
    );
    return v_id;
end;
$function$;

create or replace function public.create_workflow_run(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_definition_version_id uuid,
    p_trigger_kind text,
    p_trigger_ref text,
    p_actor_user_id uuid,
    p_idempotency_key_hash text,
    p_trigger_fingerprint text
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_workflow_key text;
    v_enabled boolean;
    v_roles text[];
    v_definition jsonb;
    v_existing_id uuid;
    v_existing_registry_id uuid;
    v_existing_definition_id uuid;
    v_existing_fingerprint text;
    v_run_id uuid;
    v_node jsonb;
begin
    if p_organization_id is null or p_workflow_registry_id is null
       or p_definition_version_id is null
       or p_trigger_kind is null or p_trigger_kind not in ('manual', 'event')
       or p_idempotency_key_hash is null
       or p_idempotency_key_hash !~ '^[0-9a-f]{64}$'
       or p_trigger_fingerprint is null
       or p_trigger_fingerprint !~ '^[0-9a-f]{64}$'
       or (p_trigger_ref is not null
           and p_trigger_ref !~ '^[A-Za-z0-9._:/@+-]{1,160}$') then
        raise exception 'WORKFLOW_RUN_INPUT_INVALID' using errcode = '22023';
    end if;

    select workflow_key, is_enabled, required_roles
      into v_workflow_key, v_enabled, v_roles
      from public.workflow_registry
     where organization_id = p_organization_id and id = p_workflow_registry_id
     for share;
    if not found or not v_enabled then
        raise exception 'WORKFLOW_NOT_ENABLED' using errcode = '42501';
    end if;

    select definition into v_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id
       and workflow_registry_id = p_workflow_registry_id
       and id = p_definition_version_id;
    if not found then
        raise exception 'WORKFLOW_DEFINITION_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_definition ->> 'trigger' is distinct from p_trigger_kind then
        raise exception 'WORKFLOW_TRIGGER_KIND_MISMATCH' using errcode = '22023';
    end if;

    if p_actor_user_id is not null and not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id and m.status = 'active'
           and (p_trigger_kind <> 'manual' or m.role = any(v_roles))
    ) then
        raise exception 'WORKFLOW_RUN_FORBIDDEN' using errcode = '42501';
    end if;
    if p_trigger_kind = 'manual' and p_actor_user_id is null then
        raise exception 'WORKFLOW_ACTOR_REQUIRED' using errcode = '42501';
    end if;

    select id, workflow_registry_id, definition_version_id, trigger_fingerprint
      into v_existing_id, v_existing_registry_id, v_existing_definition_id, v_existing_fingerprint
      from public.workflow_runs
     where organization_id = p_organization_id
       and idempotency_key_hash = p_idempotency_key_hash;
    if found then
        if v_existing_registry_id is distinct from p_workflow_registry_id
           or v_existing_definition_id is distinct from p_definition_version_id
           or v_existing_fingerprint is distinct from p_trigger_fingerprint then
            raise exception 'WORKFLOW_IDEMPOTENCY_CONFLICT' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.workflow_runs (
        organization_id, workflow_registry_id, definition_version_id,
        trigger_kind, trigger_ref, actor_user_id, idempotency_key_hash, trigger_fingerprint
    ) values (
        p_organization_id, p_workflow_registry_id, p_definition_version_id,
        p_trigger_kind, p_trigger_ref, p_actor_user_id, p_idempotency_key_hash,
        p_trigger_fingerprint
    )
    on conflict (organization_id, idempotency_key_hash) do nothing
    returning id into v_run_id;

    if v_run_id is null then
        select id, workflow_registry_id, definition_version_id, trigger_fingerprint
          into v_existing_id, v_existing_registry_id, v_existing_definition_id, v_existing_fingerprint
          from public.workflow_runs
         where organization_id = p_organization_id
           and idempotency_key_hash = p_idempotency_key_hash;
        if v_existing_registry_id is distinct from p_workflow_registry_id
           or v_existing_definition_id is distinct from p_definition_version_id
           or v_existing_fingerprint is distinct from p_trigger_fingerprint then
            raise exception 'WORKFLOW_IDEMPOTENCY_CONFLICT' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    for v_node in select value from jsonb_array_elements(v_definition -> 'nodes')
    loop
        if v_node ->> 'node_id' is null
           or coalesce(v_node ->> 'kind', '') not in (
               'condition', 'transform', 'agent.run', 'tool.execute', 'wait', 'terminal'
           )
           or jsonb_typeof(coalesce(v_node -> 'depends_on', '[]'::jsonb)) <> 'array' then
            raise exception 'WORKFLOW_DEFINITION_NODE_INVALID' using errcode = '22023';
        end if;
        insert into public.workflow_step_runs (
            organization_id, workflow_run_id, node_id, node_kind, depends_on
        ) values (
            p_organization_id, v_run_id, v_node ->> 'node_id',
            v_node ->> 'kind', coalesce(v_node -> 'depends_on', '[]'::jsonb)
        );
    end loop;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.admitted',
        'workflow_run', v_run_id::text, 'success',
        jsonb_build_object('workflow_key', v_workflow_key, 'status', 'queued')
    );
    return v_run_id;
end;
$function$;

create or replace function public.claim_workflow_step(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_seconds integer default 60
)
returns table (lease_generation bigint, attempt integer, lease_expires_at timestamptz)
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
    v_step public.workflow_step_runs%rowtype;
    v_definition jsonb;
    v_node jsonb;
begin
    if p_organization_id is null or p_workflow_run_id is null
       or p_node_id is null or p_lease_token is null
       or p_lease_seconds is null or p_lease_seconds not between 5 and 300 then
        raise exception 'WORKFLOW_CLAIM_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('queued', 'running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_CLAIMABLE' using errcode = '55000';
    end if;

    select definition into v_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id and id = v_run.definition_version_id;
    select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
     where value ->> 'node_id' = p_node_id;
    if not found then
        raise exception 'WORKFLOW_NODE_NOT_FOUND' using errcode = 'P0002';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found then
        raise exception 'WORKFLOW_STEP_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_step.status = 'running' then
        raise exception 'WORKFLOW_STEP_LEASE_REQUIRES_RECONCILIATION' using errcode = '55000';
    end if;
    if v_step.status <> 'pending' then
        raise exception 'WORKFLOW_STEP_NOT_READY' using errcode = '55000';
    end if;

    if exists (
        select 1
          from jsonb_array_elements(coalesce(v_node -> 'depends_on', '[]'::jsonb)) dependency
         where not exists (
            select 1 from public.workflow_step_runs dependency_run
             where dependency_run.organization_id = p_organization_id
               and dependency_run.workflow_run_id = p_workflow_run_id
               and dependency_run.node_id = dependency.value #>> '{}'
               and dependency_run.status = 'completed'
         )
    ) then
        raise exception 'WORKFLOW_STEP_DEPENDENCIES_NOT_READY' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'running', attempt = v_step.attempt + 1,
           lease_token = p_lease_token,
           lease_generation = v_step.lease_generation + 1,
           lease_expires_at = now() + make_interval(secs => p_lease_seconds),
           started_at = coalesce(started_at, now()), updated_at = now()
     where id = v_step.id
     returning * into v_step;

    update public.workflow_runs
       set status = 'running', started_at = coalesce(started_at, now()), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id, 'workflow.step.started',
        'workflow_step', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'node_id', p_node_id)
    );
    return query select v_step.lease_generation, v_step.attempt, v_step.lease_expires_at;
end;
$function$;

create or replace function public.complete_workflow_step(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_output_digest text default null,
    p_error_code text default null,
    p_output_ref text default null
)
returns text
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
    v_step public.workflow_step_runs%rowtype;
    v_definition jsonb;
    v_node jsonb;
    v_run_status text;
begin
    if p_status is null or p_status not in (
           'completed', 'failed', 'waiting', 'unknown_outcome', 'quarantined'
       )
       or p_organization_id is null or p_workflow_run_id is null or p_node_id is null
       or p_lease_token is null or p_lease_generation is null
       or (p_output_digest is not null and p_output_digest !~ '^[0-9a-f]{64}$')
       or (p_status in ('failed', 'unknown_outcome', 'quarantined')
           and (p_error_code is null or p_error_code !~ '^[A-Z0-9_]{1,96}$')) then
        raise exception 'WORKFLOW_COMPLETION_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_ACTIVE' using errcode = '55000';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found or v_step.status <> 'running'
       or v_step.lease_token <> p_lease_token
       or v_step.lease_generation <> p_lease_generation
       or v_step.lease_expires_at <= now() then
        raise exception 'WORKFLOW_STEP_LEASE_STALE' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = p_status, output_digest = p_output_digest,
           output_ref = p_output_ref, error_code = p_error_code,
           lease_token = null, lease_expires_at = null,
           finished_at = case when p_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = v_step.id;

    if p_status = 'failed' then
        v_run_status := 'failed';
    elsif p_status = 'unknown_outcome' then
        v_run_status := 'unknown_outcome';
    elsif p_status = 'quarantined' then
        v_run_status := 'quarantined';
    elsif p_status = 'waiting' then
        v_run_status := 'waiting';
    else
        select definition into v_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id and id = v_run.definition_version_id;
        select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
         where value ->> 'node_id' = p_node_id;
        if v_node ->> 'kind' = 'terminal'
           and v_node -> 'config' ->> 'outcome' = 'failure' then
            v_run_status := 'failed';
        elsif not exists (
            select 1 from public.workflow_step_runs s
             where s.organization_id = p_organization_id
               and s.workflow_run_id = p_workflow_run_id and s.status <> 'completed'
        ) then
            v_run_status := 'completed';
        else
            v_run_status := 'running';
        end if;
    end if;

    update public.workflow_runs
       set status = v_run_status,
           error_code = case when v_run_status in (
               'failed', 'unknown_outcome', 'quarantined'
           ) then p_error_code else null end,
           finished_at = case when v_run_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id,
        case when p_status = 'completed' then 'workflow.step.completed'
             when p_status = 'failed' then 'workflow.step.failed'
             else 'workflow.step.' || p_status end,
        'workflow_step', p_workflow_run_id::text,
        case when p_status in ('failed', 'unknown_outcome', 'quarantined')
             then 'failure' else 'success' end,
        jsonb_build_object(
            'run_id', p_workflow_run_id::text, 'node_id', p_node_id,
            'status', p_status, 'error_code', p_error_code
        )
    );

    if v_run_status in ('completed', 'failed', 'unknown_outcome', 'quarantined') then
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
        ) values (
            p_organization_id, v_run.actor_user_id,
            case when v_run_status = 'completed' then 'workflow.run.completed'
                 when v_run_status = 'failed' then 'workflow.run.failed'
                 when v_run_status = 'quarantined' then 'workflow.run.quarantined'
                 else 'workflow.run.unknown_outcome' end,
            'workflow_run', p_workflow_run_id::text,
            case when v_run_status = 'completed' then 'success' else 'failure' end,
            jsonb_build_object('run_id', p_workflow_run_id::text, 'status', v_run_status)
        );
    end if;
    return v_run_status;
end;
$function$;

create or replace function public.cancel_workflow_run(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_actor_user_id uuid
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
begin
    if p_actor_user_id is null or not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'WORKFLOW_CANCEL_FORBIDDEN' using errcode = '42501';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found then
        raise exception 'WORKFLOW_RUN_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_run.status in ('completed', 'failed', 'cancelled', 'unknown_outcome', 'quarantined') then
        return false;
    end if;
    if exists (
        select 1 from public.workflow_step_runs s
         where s.organization_id = p_organization_id
           and s.workflow_run_id = p_workflow_run_id and s.status = 'running'
    ) then
        raise exception 'WORKFLOW_CANCEL_REQUIRES_COOPERATIVE_STOP' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and status in ('pending', 'waiting');
    update public.workflow_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.cancelled',
        'workflow_run', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'status', 'cancelled')
    );
    return true;
end;
$function$;

revoke all on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    from public, anon, authenticated, service_role;
revoke all on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    from public, anon, authenticated, service_role;
revoke all on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.cancel_workflow_run(uuid, uuid, uuid)
    from public, anon, authenticated, service_role;

grant execute on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    to service_role;
grant execute on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    to service_role;
grant execute on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    to service_role;
grant execute on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    to service_role;
grant execute on function public.cancel_workflow_run(uuid, uuid, uuid)
    to service_role;

commit;
)
       or (p_output_ref is not null and p_output_ref !~ '^[A-Za-z0-9._:/-]{1,512}
           and (p_error_code is null or p_error_code !~ '^[A-Z0-9_]{1,96}$')) then
        raise exception 'WORKFLOW_COMPLETION_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_ACTIVE' using errcode = '55000';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found or v_step.status <> 'running'
       or v_step.lease_token <> p_lease_token
       or v_step.lease_generation <> p_lease_generation
       or v_step.lease_expires_at <= now() then
        raise exception 'WORKFLOW_STEP_LEASE_STALE' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = p_status, output_digest = p_output_digest,
           output_ref = p_output_ref, error_code = p_error_code,
           lease_token = null, lease_expires_at = null,
           finished_at = case when p_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = v_step.id;

    if p_status = 'failed' then
        v_run_status := 'failed';
    elsif p_status = 'unknown_outcome' then
        v_run_status := 'unknown_outcome';
    elsif p_status = 'quarantined' then
        v_run_status := 'quarantined';
    elsif p_status = 'waiting' then
        v_run_status := 'waiting';
    else
        select definition into v_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id and id = v_run.definition_version_id;
        select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
         where value ->> 'node_id' = p_node_id;
        if v_node ->> 'kind' = 'terminal'
           and v_node -> 'config' ->> 'outcome' = 'failure' then
            v_run_status := 'failed';
        elsif not exists (
            select 1 from public.workflow_step_runs s
             where s.organization_id = p_organization_id
               and s.workflow_run_id = p_workflow_run_id and s.status <> 'completed'
        ) then
            v_run_status := 'completed';
        else
            v_run_status := 'running';
        end if;
    end if;

    update public.workflow_runs
       set status = v_run_status,
           error_code = case when v_run_status in (
               'failed', 'unknown_outcome', 'quarantined'
           ) then p_error_code else null end,
           finished_at = case when v_run_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id,
        case when p_status = 'completed' then 'workflow.step.completed'
             when p_status = 'failed' then 'workflow.step.failed'
             else 'workflow.step.' || p_status end,
        'workflow_step', p_workflow_run_id::text,
        case when p_status in ('failed', 'unknown_outcome', 'quarantined')
             then 'failure' else 'success' end,
        jsonb_build_object(
            'run_id', p_workflow_run_id::text, 'node_id', p_node_id,
            'status', p_status, 'error_code', p_error_code
        )
    );

    if v_run_status in ('completed', 'failed', 'unknown_outcome', 'quarantined') then
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
        ) values (
            p_organization_id, v_run.actor_user_id,
            case when v_run_status = 'completed' then 'workflow.run.completed'
                 when v_run_status = 'failed' then 'workflow.run.failed'
                 when v_run_status = 'quarantined' then 'workflow.run.quarantined'
                 else 'workflow.run.unknown_outcome' end,
            'workflow_run', p_workflow_run_id::text,
            case when v_run_status = 'completed' then 'success' else 'failure' end,
            jsonb_build_object('run_id', p_workflow_run_id::text, 'status', v_run_status)
        );
    end if;
    return v_run_status;
end;
$function$;

create or replace function public.cancel_workflow_run(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_actor_user_id uuid
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
begin
    if p_actor_user_id is null or not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'WORKFLOW_CANCEL_FORBIDDEN' using errcode = '42501';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found then
        raise exception 'WORKFLOW_RUN_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_run.status in ('completed', 'failed', 'cancelled', 'unknown_outcome', 'quarantined') then
        return false;
    end if;
    if exists (
        select 1 from public.workflow_step_runs s
         where s.organization_id = p_organization_id
           and s.workflow_run_id = p_workflow_run_id and s.status = 'running'
    ) then
        raise exception 'WORKFLOW_CANCEL_REQUIRES_COOPERATIVE_STOP' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and status in ('pending', 'waiting');
    update public.workflow_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.cancelled',
        'workflow_run', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'status', 'cancelled')
    );
    return true;
end;
$function$;

revoke all on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    from public, anon, authenticated, service_role;
revoke all on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    from public, anon, authenticated, service_role;
revoke all on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.cancel_workflow_run(uuid, uuid, uuid)
    from public, anon, authenticated, service_role;

grant execute on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    to service_role;
grant execute on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    to service_role;
grant execute on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    to service_role;
grant execute on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    to service_role;
grant execute on function public.cancel_workflow_run(uuid, uuid, uuid)
    to service_role;

commit;
),
    output_ref text check (output_ref is null or output_ref ~ '^[A-Za-z0-9._:/-]{1,512}
    error_code text check (error_code is null or error_code ~ '^[A-Z0-9_]{1,96}$'),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    started_at timestamptz,
    finished_at timestamptz,
    unique (workflow_run_id, node_id),
    foreign key (organization_id, workflow_run_id)
        references public.workflow_runs (organization_id, id) on delete cascade,
    check (
        (status = 'running' and lease_token is not null and lease_expires_at is not null)
        or (status <> 'running' and lease_token is null and lease_expires_at is null)
    )
);

create index workflow_runs_org_status_created_idx
    on public.workflow_runs (organization_id, status, created_at);
create index workflow_step_runs_claim_idx
    on public.workflow_step_runs (status, created_at);
create index workflow_step_runs_org_run_status_idx
    on public.workflow_step_runs (organization_id, workflow_run_id, status);

alter table public.workflow_definition_versions enable row level security;
alter table public.workflow_definition_versions force row level security;
alter table public.workflow_runs enable row level security;
alter table public.workflow_runs force row level security;
alter table public.workflow_step_runs enable row level security;
alter table public.workflow_step_runs force row level security;

create policy workflow_definition_versions_select_member
    on public.workflow_definition_versions for select to authenticated
    using (private.is_org_member(organization_id));
create policy workflow_runs_select_member
    on public.workflow_runs for select to authenticated
    using (private.is_org_member(organization_id));
create policy workflow_step_runs_select_member
    on public.workflow_step_runs for select to authenticated
    using (private.is_org_member(organization_id));

revoke all on public.workflow_definition_versions, public.workflow_runs,
    public.workflow_step_runs from public, anon, authenticated, service_role;
grant select on public.workflow_definition_versions, public.workflow_runs,
    public.workflow_step_runs to authenticated, service_role;

create or replace function public.create_workflow_definition_version(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_version integer,
    p_definition jsonb,
    p_definition_digest text,
    p_actor_user_id uuid
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_workflow_key text;
    v_existing_id uuid;
    v_existing_digest text;
    v_existing_definition jsonb;
    v_id uuid;
begin
    if p_organization_id is null or p_workflow_registry_id is null
       or p_actor_user_id is null or p_version is null or p_version < 1
       or p_definition is null or jsonb_typeof(p_definition) <> 'object'
       or octet_length(p_definition::text) > 65536
       or p_definition ->> 'version' is distinct from p_version::text
       or p_definition ->> 'schema_version' is distinct from '1'
       or p_definition_digest is null
       or p_definition_digest !~ '^[0-9a-f]{64}$' then
        raise exception 'WORKFLOW_DEFINITION_INVALID' using errcode = '22023';
    end if;
    if jsonb_typeof(p_definition -> 'nodes') is distinct from 'array' then
        raise exception 'WORKFLOW_DEFINITION_NODES_INVALID' using errcode = '22023';
    end if;
    if jsonb_array_length(p_definition -> 'nodes') not between 2 and 50 then
        raise exception 'WORKFLOW_DEFINITION_NODE_COUNT_INVALID' using errcode = '22023';
    end if;

    select workflow_key into v_workflow_key
      from public.workflow_registry
     where organization_id = p_organization_id and id = p_workflow_registry_id
     for share;
    if not found then
        raise exception 'WORKFLOW_NOT_FOUND' using errcode = 'P0002';
    end if;
    if p_definition ->> 'workflow_key' is distinct from v_workflow_key then
        raise exception 'WORKFLOW_DEFINITION_KEY_MISMATCH' using errcode = '22023';
    end if;
    if not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin')
    ) then
        raise exception 'WORKFLOW_DEFINITION_FORBIDDEN' using errcode = '42501';
    end if;

    select id, definition_digest, definition
      into v_existing_id, v_existing_digest, v_existing_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id
       and workflow_registry_id = p_workflow_registry_id and version = p_version
     for update;
    if found then
        if v_existing_digest is distinct from p_definition_digest
           or v_existing_definition is distinct from p_definition then
            raise exception 'WORKFLOW_VERSION_IMMUTABLE' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.workflow_definition_versions (
        organization_id, workflow_registry_id, version,
        definition, definition_digest, created_by
    ) values (
        p_organization_id, p_workflow_registry_id, p_version,
        p_definition, p_definition_digest, p_actor_user_id
    )
    on conflict (organization_id, workflow_registry_id, version) do nothing
    returning id into v_id;

    if v_id is null then
        select id, definition_digest, definition
          into v_existing_id, v_existing_digest, v_existing_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id
           and workflow_registry_id = p_workflow_registry_id and version = p_version
         for update;
        if v_existing_digest is distinct from p_definition_digest
           or v_existing_definition is distinct from p_definition then
            raise exception 'WORKFLOW_VERSION_IMMUTABLE' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.definition.created',
        'workflow', v_workflow_key, 'success',
        jsonb_build_object('workflow_key', v_workflow_key, 'definition_version', p_version)
    );
    return v_id;
end;
$function$;

create or replace function public.create_workflow_run(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_definition_version_id uuid,
    p_trigger_kind text,
    p_trigger_ref text,
    p_actor_user_id uuid,
    p_idempotency_key_hash text,
    p_trigger_fingerprint text
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_workflow_key text;
    v_enabled boolean;
    v_roles text[];
    v_definition jsonb;
    v_existing_id uuid;
    v_existing_registry_id uuid;
    v_existing_definition_id uuid;
    v_existing_fingerprint text;
    v_run_id uuid;
    v_node jsonb;
begin
    if p_organization_id is null or p_workflow_registry_id is null
       or p_definition_version_id is null
       or p_trigger_kind is null or p_trigger_kind not in ('manual', 'event')
       or p_idempotency_key_hash is null
       or p_idempotency_key_hash !~ '^[0-9a-f]{64}$'
       or p_trigger_fingerprint is null
       or p_trigger_fingerprint !~ '^[0-9a-f]{64}$'
       or (p_trigger_ref is not null
           and p_trigger_ref !~ '^[A-Za-z0-9._:/@+-]{1,160}$') then
        raise exception 'WORKFLOW_RUN_INPUT_INVALID' using errcode = '22023';
    end if;

    select workflow_key, is_enabled, required_roles
      into v_workflow_key, v_enabled, v_roles
      from public.workflow_registry
     where organization_id = p_organization_id and id = p_workflow_registry_id
     for share;
    if not found or not v_enabled then
        raise exception 'WORKFLOW_NOT_ENABLED' using errcode = '42501';
    end if;

    select definition into v_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id
       and workflow_registry_id = p_workflow_registry_id
       and id = p_definition_version_id;
    if not found then
        raise exception 'WORKFLOW_DEFINITION_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_definition ->> 'trigger' is distinct from p_trigger_kind then
        raise exception 'WORKFLOW_TRIGGER_KIND_MISMATCH' using errcode = '22023';
    end if;

    if p_actor_user_id is not null and not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id and m.status = 'active'
           and (p_trigger_kind <> 'manual' or m.role = any(v_roles))
    ) then
        raise exception 'WORKFLOW_RUN_FORBIDDEN' using errcode = '42501';
    end if;
    if p_trigger_kind = 'manual' and p_actor_user_id is null then
        raise exception 'WORKFLOW_ACTOR_REQUIRED' using errcode = '42501';
    end if;

    select id, workflow_registry_id, definition_version_id, trigger_fingerprint
      into v_existing_id, v_existing_registry_id, v_existing_definition_id, v_existing_fingerprint
      from public.workflow_runs
     where organization_id = p_organization_id
       and idempotency_key_hash = p_idempotency_key_hash;
    if found then
        if v_existing_registry_id is distinct from p_workflow_registry_id
           or v_existing_definition_id is distinct from p_definition_version_id
           or v_existing_fingerprint is distinct from p_trigger_fingerprint then
            raise exception 'WORKFLOW_IDEMPOTENCY_CONFLICT' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.workflow_runs (
        organization_id, workflow_registry_id, definition_version_id,
        trigger_kind, trigger_ref, actor_user_id, idempotency_key_hash, trigger_fingerprint
    ) values (
        p_organization_id, p_workflow_registry_id, p_definition_version_id,
        p_trigger_kind, p_trigger_ref, p_actor_user_id, p_idempotency_key_hash,
        p_trigger_fingerprint
    )
    on conflict (organization_id, idempotency_key_hash) do nothing
    returning id into v_run_id;

    if v_run_id is null then
        select id, workflow_registry_id, definition_version_id, trigger_fingerprint
          into v_existing_id, v_existing_registry_id, v_existing_definition_id, v_existing_fingerprint
          from public.workflow_runs
         where organization_id = p_organization_id
           and idempotency_key_hash = p_idempotency_key_hash;
        if v_existing_registry_id is distinct from p_workflow_registry_id
           or v_existing_definition_id is distinct from p_definition_version_id
           or v_existing_fingerprint is distinct from p_trigger_fingerprint then
            raise exception 'WORKFLOW_IDEMPOTENCY_CONFLICT' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    for v_node in select value from jsonb_array_elements(v_definition -> 'nodes')
    loop
        if v_node ->> 'node_id' is null
           or coalesce(v_node ->> 'kind', '') not in (
               'condition', 'transform', 'agent.run', 'tool.execute', 'wait', 'terminal'
           )
           or jsonb_typeof(coalesce(v_node -> 'depends_on', '[]'::jsonb)) <> 'array' then
            raise exception 'WORKFLOW_DEFINITION_NODE_INVALID' using errcode = '22023';
        end if;
        insert into public.workflow_step_runs (
            organization_id, workflow_run_id, node_id, node_kind, depends_on
        ) values (
            p_organization_id, v_run_id, v_node ->> 'node_id',
            v_node ->> 'kind', coalesce(v_node -> 'depends_on', '[]'::jsonb)
        );
    end loop;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.admitted',
        'workflow_run', v_run_id::text, 'success',
        jsonb_build_object('workflow_key', v_workflow_key, 'status', 'queued')
    );
    return v_run_id;
end;
$function$;

create or replace function public.claim_workflow_step(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_seconds integer default 60
)
returns table (lease_generation bigint, attempt integer, lease_expires_at timestamptz)
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
    v_step public.workflow_step_runs%rowtype;
    v_definition jsonb;
    v_node jsonb;
begin
    if p_organization_id is null or p_workflow_run_id is null
       or p_node_id is null or p_lease_token is null
       or p_lease_seconds is null or p_lease_seconds not between 5 and 300 then
        raise exception 'WORKFLOW_CLAIM_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('queued', 'running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_CLAIMABLE' using errcode = '55000';
    end if;

    select definition into v_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id and id = v_run.definition_version_id;
    select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
     where value ->> 'node_id' = p_node_id;
    if not found then
        raise exception 'WORKFLOW_NODE_NOT_FOUND' using errcode = 'P0002';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found then
        raise exception 'WORKFLOW_STEP_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_step.status = 'running' then
        raise exception 'WORKFLOW_STEP_LEASE_REQUIRES_RECONCILIATION' using errcode = '55000';
    end if;
    if v_step.status <> 'pending' then
        raise exception 'WORKFLOW_STEP_NOT_READY' using errcode = '55000';
    end if;

    if exists (
        select 1
          from jsonb_array_elements(coalesce(v_node -> 'depends_on', '[]'::jsonb)) dependency
         where not exists (
            select 1 from public.workflow_step_runs dependency_run
             where dependency_run.organization_id = p_organization_id
               and dependency_run.workflow_run_id = p_workflow_run_id
               and dependency_run.node_id = dependency.value #>> '{}'
               and dependency_run.status = 'completed'
         )
    ) then
        raise exception 'WORKFLOW_STEP_DEPENDENCIES_NOT_READY' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'running', attempt = v_step.attempt + 1,
           lease_token = p_lease_token,
           lease_generation = v_step.lease_generation + 1,
           lease_expires_at = now() + make_interval(secs => p_lease_seconds),
           started_at = coalesce(started_at, now()), updated_at = now()
     where id = v_step.id
     returning * into v_step;

    update public.workflow_runs
       set status = 'running', started_at = coalesce(started_at, now()), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id, 'workflow.step.started',
        'workflow_step', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'node_id', p_node_id)
    );
    return query select v_step.lease_generation, v_step.attempt, v_step.lease_expires_at;
end;
$function$;

create or replace function public.complete_workflow_step(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_output_digest text default null,
    p_error_code text default null,
    p_output_ref text default null
)
returns text
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
    v_step public.workflow_step_runs%rowtype;
    v_definition jsonb;
    v_node jsonb;
    v_run_status text;
begin
    if p_status is null or p_status not in (
           'completed', 'failed', 'waiting', 'unknown_outcome', 'quarantined'
       )
       or p_organization_id is null or p_workflow_run_id is null or p_node_id is null
       or p_lease_token is null or p_lease_generation is null
       or (p_output_digest is not null and p_output_digest !~ '^[0-9a-f]{64}$')
       or (p_status in ('failed', 'unknown_outcome', 'quarantined')
           and (p_error_code is null or p_error_code !~ '^[A-Z0-9_]{1,96}$')) then
        raise exception 'WORKFLOW_COMPLETION_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_ACTIVE' using errcode = '55000';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found or v_step.status <> 'running'
       or v_step.lease_token <> p_lease_token
       or v_step.lease_generation <> p_lease_generation
       or v_step.lease_expires_at <= now() then
        raise exception 'WORKFLOW_STEP_LEASE_STALE' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = p_status, output_digest = p_output_digest,
           output_ref = p_output_ref, error_code = p_error_code,
           lease_token = null, lease_expires_at = null,
           finished_at = case when p_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = v_step.id;

    if p_status = 'failed' then
        v_run_status := 'failed';
    elsif p_status = 'unknown_outcome' then
        v_run_status := 'unknown_outcome';
    elsif p_status = 'quarantined' then
        v_run_status := 'quarantined';
    elsif p_status = 'waiting' then
        v_run_status := 'waiting';
    else
        select definition into v_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id and id = v_run.definition_version_id;
        select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
         where value ->> 'node_id' = p_node_id;
        if v_node ->> 'kind' = 'terminal'
           and v_node -> 'config' ->> 'outcome' = 'failure' then
            v_run_status := 'failed';
        elsif not exists (
            select 1 from public.workflow_step_runs s
             where s.organization_id = p_organization_id
               and s.workflow_run_id = p_workflow_run_id and s.status <> 'completed'
        ) then
            v_run_status := 'completed';
        else
            v_run_status := 'running';
        end if;
    end if;

    update public.workflow_runs
       set status = v_run_status,
           error_code = case when v_run_status in (
               'failed', 'unknown_outcome', 'quarantined'
           ) then p_error_code else null end,
           finished_at = case when v_run_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id,
        case when p_status = 'completed' then 'workflow.step.completed'
             when p_status = 'failed' then 'workflow.step.failed'
             else 'workflow.step.' || p_status end,
        'workflow_step', p_workflow_run_id::text,
        case when p_status in ('failed', 'unknown_outcome', 'quarantined')
             then 'failure' else 'success' end,
        jsonb_build_object(
            'run_id', p_workflow_run_id::text, 'node_id', p_node_id,
            'status', p_status, 'error_code', p_error_code
        )
    );

    if v_run_status in ('completed', 'failed', 'unknown_outcome', 'quarantined') then
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
        ) values (
            p_organization_id, v_run.actor_user_id,
            case when v_run_status = 'completed' then 'workflow.run.completed'
                 when v_run_status = 'failed' then 'workflow.run.failed'
                 when v_run_status = 'quarantined' then 'workflow.run.quarantined'
                 else 'workflow.run.unknown_outcome' end,
            'workflow_run', p_workflow_run_id::text,
            case when v_run_status = 'completed' then 'success' else 'failure' end,
            jsonb_build_object('run_id', p_workflow_run_id::text, 'status', v_run_status)
        );
    end if;
    return v_run_status;
end;
$function$;

create or replace function public.cancel_workflow_run(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_actor_user_id uuid
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
begin
    if p_actor_user_id is null or not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'WORKFLOW_CANCEL_FORBIDDEN' using errcode = '42501';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found then
        raise exception 'WORKFLOW_RUN_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_run.status in ('completed', 'failed', 'cancelled', 'unknown_outcome', 'quarantined') then
        return false;
    end if;
    if exists (
        select 1 from public.workflow_step_runs s
         where s.organization_id = p_organization_id
           and s.workflow_run_id = p_workflow_run_id and s.status = 'running'
    ) then
        raise exception 'WORKFLOW_CANCEL_REQUIRES_COOPERATIVE_STOP' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and status in ('pending', 'waiting');
    update public.workflow_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.cancelled',
        'workflow_run', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'status', 'cancelled')
    );
    return true;
end;
$function$;

revoke all on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    from public, anon, authenticated, service_role;
revoke all on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    from public, anon, authenticated, service_role;
revoke all on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.cancel_workflow_run(uuid, uuid, uuid)
    from public, anon, authenticated, service_role;

grant execute on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    to service_role;
grant execute on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    to service_role;
grant execute on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    to service_role;
grant execute on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    to service_role;
grant execute on function public.cancel_workflow_run(uuid, uuid, uuid)
    to service_role;

commit;
),
    error_code text check (error_code is null or error_code ~ '^[A-Z0-9_]{1,96}$'),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    started_at timestamptz,
    finished_at timestamptz,
    unique (workflow_run_id, node_id),
    foreign key (organization_id, workflow_run_id)
        references public.workflow_runs (organization_id, id) on delete cascade,
    check (
        (status = 'running' and lease_token is not null and lease_expires_at is not null)
        or (status <> 'running' and lease_token is null and lease_expires_at is null)
    )
);

create index workflow_runs_org_status_created_idx
    on public.workflow_runs (organization_id, status, created_at);
create index workflow_step_runs_claim_idx
    on public.workflow_step_runs (status, created_at);
create index workflow_step_runs_org_run_status_idx
    on public.workflow_step_runs (organization_id, workflow_run_id, status);

alter table public.workflow_definition_versions enable row level security;
alter table public.workflow_definition_versions force row level security;
alter table public.workflow_runs enable row level security;
alter table public.workflow_runs force row level security;
alter table public.workflow_step_runs enable row level security;
alter table public.workflow_step_runs force row level security;

create policy workflow_definition_versions_select_member
    on public.workflow_definition_versions for select to authenticated
    using (private.is_org_member(organization_id));
create policy workflow_runs_select_member
    on public.workflow_runs for select to authenticated
    using (private.is_org_member(organization_id));
create policy workflow_step_runs_select_member
    on public.workflow_step_runs for select to authenticated
    using (private.is_org_member(organization_id));

revoke all on public.workflow_definition_versions, public.workflow_runs,
    public.workflow_step_runs from public, anon, authenticated, service_role;
grant select on public.workflow_definition_versions, public.workflow_runs,
    public.workflow_step_runs to authenticated, service_role;

create or replace function public.create_workflow_definition_version(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_version integer,
    p_definition jsonb,
    p_definition_digest text,
    p_actor_user_id uuid
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_workflow_key text;
    v_existing_id uuid;
    v_existing_digest text;
    v_existing_definition jsonb;
    v_id uuid;
begin
    if p_organization_id is null or p_workflow_registry_id is null
       or p_actor_user_id is null or p_version is null or p_version < 1
       or p_definition is null or jsonb_typeof(p_definition) <> 'object'
       or octet_length(p_definition::text) > 65536
       or p_definition ->> 'version' is distinct from p_version::text
       or p_definition ->> 'schema_version' is distinct from '1'
       or p_definition_digest is null
       or p_definition_digest !~ '^[0-9a-f]{64}$' then
        raise exception 'WORKFLOW_DEFINITION_INVALID' using errcode = '22023';
    end if;
    if jsonb_typeof(p_definition -> 'nodes') is distinct from 'array' then
        raise exception 'WORKFLOW_DEFINITION_NODES_INVALID' using errcode = '22023';
    end if;
    if jsonb_array_length(p_definition -> 'nodes') not between 2 and 50 then
        raise exception 'WORKFLOW_DEFINITION_NODE_COUNT_INVALID' using errcode = '22023';
    end if;

    select workflow_key into v_workflow_key
      from public.workflow_registry
     where organization_id = p_organization_id and id = p_workflow_registry_id
     for share;
    if not found then
        raise exception 'WORKFLOW_NOT_FOUND' using errcode = 'P0002';
    end if;
    if p_definition ->> 'workflow_key' is distinct from v_workflow_key then
        raise exception 'WORKFLOW_DEFINITION_KEY_MISMATCH' using errcode = '22023';
    end if;
    if not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin')
    ) then
        raise exception 'WORKFLOW_DEFINITION_FORBIDDEN' using errcode = '42501';
    end if;

    select id, definition_digest, definition
      into v_existing_id, v_existing_digest, v_existing_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id
       and workflow_registry_id = p_workflow_registry_id and version = p_version
     for update;
    if found then
        if v_existing_digest is distinct from p_definition_digest
           or v_existing_definition is distinct from p_definition then
            raise exception 'WORKFLOW_VERSION_IMMUTABLE' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.workflow_definition_versions (
        organization_id, workflow_registry_id, version,
        definition, definition_digest, created_by
    ) values (
        p_organization_id, p_workflow_registry_id, p_version,
        p_definition, p_definition_digest, p_actor_user_id
    )
    on conflict (organization_id, workflow_registry_id, version) do nothing
    returning id into v_id;

    if v_id is null then
        select id, definition_digest, definition
          into v_existing_id, v_existing_digest, v_existing_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id
           and workflow_registry_id = p_workflow_registry_id and version = p_version
         for update;
        if v_existing_digest is distinct from p_definition_digest
           or v_existing_definition is distinct from p_definition then
            raise exception 'WORKFLOW_VERSION_IMMUTABLE' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.definition.created',
        'workflow', v_workflow_key, 'success',
        jsonb_build_object('workflow_key', v_workflow_key, 'definition_version', p_version)
    );
    return v_id;
end;
$function$;

create or replace function public.create_workflow_run(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_definition_version_id uuid,
    p_trigger_kind text,
    p_trigger_ref text,
    p_actor_user_id uuid,
    p_idempotency_key_hash text,
    p_trigger_fingerprint text
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_workflow_key text;
    v_enabled boolean;
    v_roles text[];
    v_definition jsonb;
    v_existing_id uuid;
    v_existing_registry_id uuid;
    v_existing_definition_id uuid;
    v_existing_fingerprint text;
    v_run_id uuid;
    v_node jsonb;
begin
    if p_organization_id is null or p_workflow_registry_id is null
       or p_definition_version_id is null
       or p_trigger_kind is null or p_trigger_kind not in ('manual', 'event')
       or p_idempotency_key_hash is null
       or p_idempotency_key_hash !~ '^[0-9a-f]{64}$'
       or p_trigger_fingerprint is null
       or p_trigger_fingerprint !~ '^[0-9a-f]{64}$'
       or (p_trigger_ref is not null
           and p_trigger_ref !~ '^[A-Za-z0-9._:/@+-]{1,160}$') then
        raise exception 'WORKFLOW_RUN_INPUT_INVALID' using errcode = '22023';
    end if;

    select workflow_key, is_enabled, required_roles
      into v_workflow_key, v_enabled, v_roles
      from public.workflow_registry
     where organization_id = p_organization_id and id = p_workflow_registry_id
     for share;
    if not found or not v_enabled then
        raise exception 'WORKFLOW_NOT_ENABLED' using errcode = '42501';
    end if;

    select definition into v_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id
       and workflow_registry_id = p_workflow_registry_id
       and id = p_definition_version_id;
    if not found then
        raise exception 'WORKFLOW_DEFINITION_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_definition ->> 'trigger' is distinct from p_trigger_kind then
        raise exception 'WORKFLOW_TRIGGER_KIND_MISMATCH' using errcode = '22023';
    end if;

    if p_actor_user_id is not null and not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id and m.status = 'active'
           and (p_trigger_kind <> 'manual' or m.role = any(v_roles))
    ) then
        raise exception 'WORKFLOW_RUN_FORBIDDEN' using errcode = '42501';
    end if;
    if p_trigger_kind = 'manual' and p_actor_user_id is null then
        raise exception 'WORKFLOW_ACTOR_REQUIRED' using errcode = '42501';
    end if;

    select id, workflow_registry_id, definition_version_id, trigger_fingerprint
      into v_existing_id, v_existing_registry_id, v_existing_definition_id, v_existing_fingerprint
      from public.workflow_runs
     where organization_id = p_organization_id
       and idempotency_key_hash = p_idempotency_key_hash;
    if found then
        if v_existing_registry_id is distinct from p_workflow_registry_id
           or v_existing_definition_id is distinct from p_definition_version_id
           or v_existing_fingerprint is distinct from p_trigger_fingerprint then
            raise exception 'WORKFLOW_IDEMPOTENCY_CONFLICT' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.workflow_runs (
        organization_id, workflow_registry_id, definition_version_id,
        trigger_kind, trigger_ref, actor_user_id, idempotency_key_hash, trigger_fingerprint
    ) values (
        p_organization_id, p_workflow_registry_id, p_definition_version_id,
        p_trigger_kind, p_trigger_ref, p_actor_user_id, p_idempotency_key_hash,
        p_trigger_fingerprint
    )
    on conflict (organization_id, idempotency_key_hash) do nothing
    returning id into v_run_id;

    if v_run_id is null then
        select id, workflow_registry_id, definition_version_id, trigger_fingerprint
          into v_existing_id, v_existing_registry_id, v_existing_definition_id, v_existing_fingerprint
          from public.workflow_runs
         where organization_id = p_organization_id
           and idempotency_key_hash = p_idempotency_key_hash;
        if v_existing_registry_id is distinct from p_workflow_registry_id
           or v_existing_definition_id is distinct from p_definition_version_id
           or v_existing_fingerprint is distinct from p_trigger_fingerprint then
            raise exception 'WORKFLOW_IDEMPOTENCY_CONFLICT' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    for v_node in select value from jsonb_array_elements(v_definition -> 'nodes')
    loop
        if v_node ->> 'node_id' is null
           or coalesce(v_node ->> 'kind', '') not in (
               'condition', 'transform', 'agent.run', 'tool.execute', 'wait', 'terminal'
           )
           or jsonb_typeof(coalesce(v_node -> 'depends_on', '[]'::jsonb)) <> 'array' then
            raise exception 'WORKFLOW_DEFINITION_NODE_INVALID' using errcode = '22023';
        end if;
        insert into public.workflow_step_runs (
            organization_id, workflow_run_id, node_id, node_kind, depends_on
        ) values (
            p_organization_id, v_run_id, v_node ->> 'node_id',
            v_node ->> 'kind', coalesce(v_node -> 'depends_on', '[]'::jsonb)
        );
    end loop;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.admitted',
        'workflow_run', v_run_id::text, 'success',
        jsonb_build_object('workflow_key', v_workflow_key, 'status', 'queued')
    );
    return v_run_id;
end;
$function$;

create or replace function public.claim_workflow_step(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_seconds integer default 60
)
returns table (lease_generation bigint, attempt integer, lease_expires_at timestamptz)
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
    v_step public.workflow_step_runs%rowtype;
    v_definition jsonb;
    v_node jsonb;
begin
    if p_organization_id is null or p_workflow_run_id is null
       or p_node_id is null or p_lease_token is null
       or p_lease_seconds is null or p_lease_seconds not between 5 and 300 then
        raise exception 'WORKFLOW_CLAIM_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('queued', 'running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_CLAIMABLE' using errcode = '55000';
    end if;

    select definition into v_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id and id = v_run.definition_version_id;
    select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
     where value ->> 'node_id' = p_node_id;
    if not found then
        raise exception 'WORKFLOW_NODE_NOT_FOUND' using errcode = 'P0002';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found then
        raise exception 'WORKFLOW_STEP_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_step.status = 'running' then
        raise exception 'WORKFLOW_STEP_LEASE_REQUIRES_RECONCILIATION' using errcode = '55000';
    end if;
    if v_step.status <> 'pending' then
        raise exception 'WORKFLOW_STEP_NOT_READY' using errcode = '55000';
    end if;

    if exists (
        select 1
          from jsonb_array_elements(coalesce(v_node -> 'depends_on', '[]'::jsonb)) dependency
         where not exists (
            select 1 from public.workflow_step_runs dependency_run
             where dependency_run.organization_id = p_organization_id
               and dependency_run.workflow_run_id = p_workflow_run_id
               and dependency_run.node_id = dependency.value #>> '{}'
               and dependency_run.status = 'completed'
         )
    ) then
        raise exception 'WORKFLOW_STEP_DEPENDENCIES_NOT_READY' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'running', attempt = v_step.attempt + 1,
           lease_token = p_lease_token,
           lease_generation = v_step.lease_generation + 1,
           lease_expires_at = now() + make_interval(secs => p_lease_seconds),
           started_at = coalesce(started_at, now()), updated_at = now()
     where id = v_step.id
     returning * into v_step;

    update public.workflow_runs
       set status = 'running', started_at = coalesce(started_at, now()), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id, 'workflow.step.started',
        'workflow_step', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'node_id', p_node_id)
    );
    return query select v_step.lease_generation, v_step.attempt, v_step.lease_expires_at;
end;
$function$;

create or replace function public.complete_workflow_step(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_output_digest text default null,
    p_error_code text default null,
    p_output_ref text default null
)
returns text
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
    v_step public.workflow_step_runs%rowtype;
    v_definition jsonb;
    v_node jsonb;
    v_run_status text;
begin
    if p_status is null or p_status not in (
           'completed', 'failed', 'waiting', 'unknown_outcome', 'quarantined'
       )
       or p_organization_id is null or p_workflow_run_id is null or p_node_id is null
       or p_lease_token is null or p_lease_generation is null
       or (p_output_digest is not null and p_output_digest !~ '^[0-9a-f]{64}$')
       or (p_status in ('failed', 'unknown_outcome', 'quarantined')
           and (p_error_code is null or p_error_code !~ '^[A-Z0-9_]{1,96}$')) then
        raise exception 'WORKFLOW_COMPLETION_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_ACTIVE' using errcode = '55000';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found or v_step.status <> 'running'
       or v_step.lease_token <> p_lease_token
       or v_step.lease_generation <> p_lease_generation
       or v_step.lease_expires_at <= now() then
        raise exception 'WORKFLOW_STEP_LEASE_STALE' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = p_status, output_digest = p_output_digest,
           output_ref = p_output_ref, error_code = p_error_code,
           lease_token = null, lease_expires_at = null,
           finished_at = case when p_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = v_step.id;

    if p_status = 'failed' then
        v_run_status := 'failed';
    elsif p_status = 'unknown_outcome' then
        v_run_status := 'unknown_outcome';
    elsif p_status = 'quarantined' then
        v_run_status := 'quarantined';
    elsif p_status = 'waiting' then
        v_run_status := 'waiting';
    else
        select definition into v_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id and id = v_run.definition_version_id;
        select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
         where value ->> 'node_id' = p_node_id;
        if v_node ->> 'kind' = 'terminal'
           and v_node -> 'config' ->> 'outcome' = 'failure' then
            v_run_status := 'failed';
        elsif not exists (
            select 1 from public.workflow_step_runs s
             where s.organization_id = p_organization_id
               and s.workflow_run_id = p_workflow_run_id and s.status <> 'completed'
        ) then
            v_run_status := 'completed';
        else
            v_run_status := 'running';
        end if;
    end if;

    update public.workflow_runs
       set status = v_run_status,
           error_code = case when v_run_status in (
               'failed', 'unknown_outcome', 'quarantined'
           ) then p_error_code else null end,
           finished_at = case when v_run_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id,
        case when p_status = 'completed' then 'workflow.step.completed'
             when p_status = 'failed' then 'workflow.step.failed'
             else 'workflow.step.' || p_status end,
        'workflow_step', p_workflow_run_id::text,
        case when p_status in ('failed', 'unknown_outcome', 'quarantined')
             then 'failure' else 'success' end,
        jsonb_build_object(
            'run_id', p_workflow_run_id::text, 'node_id', p_node_id,
            'status', p_status, 'error_code', p_error_code
        )
    );

    if v_run_status in ('completed', 'failed', 'unknown_outcome', 'quarantined') then
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
        ) values (
            p_organization_id, v_run.actor_user_id,
            case when v_run_status = 'completed' then 'workflow.run.completed'
                 when v_run_status = 'failed' then 'workflow.run.failed'
                 when v_run_status = 'quarantined' then 'workflow.run.quarantined'
                 else 'workflow.run.unknown_outcome' end,
            'workflow_run', p_workflow_run_id::text,
            case when v_run_status = 'completed' then 'success' else 'failure' end,
            jsonb_build_object('run_id', p_workflow_run_id::text, 'status', v_run_status)
        );
    end if;
    return v_run_status;
end;
$function$;

create or replace function public.cancel_workflow_run(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_actor_user_id uuid
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
begin
    if p_actor_user_id is null or not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'WORKFLOW_CANCEL_FORBIDDEN' using errcode = '42501';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found then
        raise exception 'WORKFLOW_RUN_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_run.status in ('completed', 'failed', 'cancelled', 'unknown_outcome', 'quarantined') then
        return false;
    end if;
    if exists (
        select 1 from public.workflow_step_runs s
         where s.organization_id = p_organization_id
           and s.workflow_run_id = p_workflow_run_id and s.status = 'running'
    ) then
        raise exception 'WORKFLOW_CANCEL_REQUIRES_COOPERATIVE_STOP' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and status in ('pending', 'waiting');
    update public.workflow_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.cancelled',
        'workflow_run', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'status', 'cancelled')
    );
    return true;
end;
$function$;

revoke all on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    from public, anon, authenticated, service_role;
revoke all on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    from public, anon, authenticated, service_role;
revoke all on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.cancel_workflow_run(uuid, uuid, uuid)
    from public, anon, authenticated, service_role;

grant execute on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    to service_role;
grant execute on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    to service_role;
grant execute on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    to service_role;
grant execute on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    to service_role;
grant execute on function public.cancel_workflow_run(uuid, uuid, uuid)
    to service_role;

commit;
)
       or (p_status in ('failed', 'unknown_outcome', 'quarantined')
           and (p_error_code is null or p_error_code !~ '^[A-Z0-9_]{1,96}$')) then
        raise exception 'WORKFLOW_COMPLETION_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_ACTIVE' using errcode = '55000';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found or v_step.status <> 'running'
       or v_step.lease_token <> p_lease_token
       or v_step.lease_generation <> p_lease_generation
       or v_step.lease_expires_at <= now() then
        raise exception 'WORKFLOW_STEP_LEASE_STALE' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = p_status, output_digest = p_output_digest,
           output_ref = p_output_ref, error_code = p_error_code,
           lease_token = null, lease_expires_at = null,
           finished_at = case when p_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = v_step.id;

    if p_status = 'failed' then
        v_run_status := 'failed';
    elsif p_status = 'unknown_outcome' then
        v_run_status := 'unknown_outcome';
    elsif p_status = 'quarantined' then
        v_run_status := 'quarantined';
    elsif p_status = 'waiting' then
        v_run_status := 'waiting';
    else
        select definition into v_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id and id = v_run.definition_version_id;
        select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
         where value ->> 'node_id' = p_node_id;
        if v_node ->> 'kind' = 'terminal'
           and v_node -> 'config' ->> 'outcome' = 'failure' then
            v_run_status := 'failed';
        elsif not exists (
            select 1 from public.workflow_step_runs s
             where s.organization_id = p_organization_id
               and s.workflow_run_id = p_workflow_run_id and s.status <> 'completed'
        ) then
            v_run_status := 'completed';
        else
            v_run_status := 'running';
        end if;
    end if;

    update public.workflow_runs
       set status = v_run_status,
           error_code = case when v_run_status in (
               'failed', 'unknown_outcome', 'quarantined'
           ) then p_error_code else null end,
           finished_at = case when v_run_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id,
        case when p_status = 'completed' then 'workflow.step.completed'
             when p_status = 'failed' then 'workflow.step.failed'
             else 'workflow.step.' || p_status end,
        'workflow_step', p_workflow_run_id::text,
        case when p_status in ('failed', 'unknown_outcome', 'quarantined')
             then 'failure' else 'success' end,
        jsonb_build_object(
            'run_id', p_workflow_run_id::text, 'node_id', p_node_id,
            'status', p_status, 'error_code', p_error_code
        )
    );

    if v_run_status in ('completed', 'failed', 'unknown_outcome', 'quarantined') then
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
        ) values (
            p_organization_id, v_run.actor_user_id,
            case when v_run_status = 'completed' then 'workflow.run.completed'
                 when v_run_status = 'failed' then 'workflow.run.failed'
                 when v_run_status = 'quarantined' then 'workflow.run.quarantined'
                 else 'workflow.run.unknown_outcome' end,
            'workflow_run', p_workflow_run_id::text,
            case when v_run_status = 'completed' then 'success' else 'failure' end,
            jsonb_build_object('run_id', p_workflow_run_id::text, 'status', v_run_status)
        );
    end if;
    return v_run_status;
end;
$function$;

create or replace function public.cancel_workflow_run(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_actor_user_id uuid
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
begin
    if p_actor_user_id is null or not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'WORKFLOW_CANCEL_FORBIDDEN' using errcode = '42501';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found then
        raise exception 'WORKFLOW_RUN_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_run.status in ('completed', 'failed', 'cancelled', 'unknown_outcome', 'quarantined') then
        return false;
    end if;
    if exists (
        select 1 from public.workflow_step_runs s
         where s.organization_id = p_organization_id
           and s.workflow_run_id = p_workflow_run_id and s.status = 'running'
    ) then
        raise exception 'WORKFLOW_CANCEL_REQUIRES_COOPERATIVE_STOP' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and status in ('pending', 'waiting');
    update public.workflow_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.cancelled',
        'workflow_run', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'status', 'cancelled')
    );
    return true;
end;
$function$;

revoke all on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    from public, anon, authenticated, service_role;
revoke all on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    from public, anon, authenticated, service_role;
revoke all on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.cancel_workflow_run(uuid, uuid, uuid)
    from public, anon, authenticated, service_role;

grant execute on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    to service_role;
grant execute on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    to service_role;
grant execute on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    to service_role;
grant execute on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    to service_role;
grant execute on function public.cancel_workflow_run(uuid, uuid, uuid)
    to service_role;

commit;
),
    output_ref text check (output_ref is null or output_ref ~ '^[A-Za-z0-9._:/-]{1,512}
    error_code text check (error_code is null or error_code ~ '^[A-Z0-9_]{1,96}$'),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    started_at timestamptz,
    finished_at timestamptz,
    unique (workflow_run_id, node_id),
    foreign key (organization_id, workflow_run_id)
        references public.workflow_runs (organization_id, id) on delete cascade,
    check (
        (status = 'running' and lease_token is not null and lease_expires_at is not null)
        or (status <> 'running' and lease_token is null and lease_expires_at is null)
    )
);

create index workflow_runs_org_status_created_idx
    on public.workflow_runs (organization_id, status, created_at);
create index workflow_step_runs_claim_idx
    on public.workflow_step_runs (status, created_at);
create index workflow_step_runs_org_run_status_idx
    on public.workflow_step_runs (organization_id, workflow_run_id, status);

alter table public.workflow_definition_versions enable row level security;
alter table public.workflow_definition_versions force row level security;
alter table public.workflow_runs enable row level security;
alter table public.workflow_runs force row level security;
alter table public.workflow_step_runs enable row level security;
alter table public.workflow_step_runs force row level security;

create policy workflow_definition_versions_select_member
    on public.workflow_definition_versions for select to authenticated
    using (private.is_org_member(organization_id));
create policy workflow_runs_select_member
    on public.workflow_runs for select to authenticated
    using (private.is_org_member(organization_id));
create policy workflow_step_runs_select_member
    on public.workflow_step_runs for select to authenticated
    using (private.is_org_member(organization_id));

revoke all on public.workflow_definition_versions, public.workflow_runs,
    public.workflow_step_runs from public, anon, authenticated, service_role;
grant select on public.workflow_definition_versions, public.workflow_runs,
    public.workflow_step_runs to authenticated, service_role;

create or replace function public.create_workflow_definition_version(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_version integer,
    p_definition jsonb,
    p_definition_digest text,
    p_actor_user_id uuid
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_workflow_key text;
    v_existing_id uuid;
    v_existing_digest text;
    v_existing_definition jsonb;
    v_id uuid;
begin
    if p_organization_id is null or p_workflow_registry_id is null
       or p_actor_user_id is null or p_version is null or p_version < 1
       or p_definition is null or jsonb_typeof(p_definition) <> 'object'
       or octet_length(p_definition::text) > 65536
       or p_definition ->> 'version' is distinct from p_version::text
       or p_definition ->> 'schema_version' is distinct from '1'
       or p_definition_digest is null
       or p_definition_digest !~ '^[0-9a-f]{64}$' then
        raise exception 'WORKFLOW_DEFINITION_INVALID' using errcode = '22023';
    end if;
    if jsonb_typeof(p_definition -> 'nodes') is distinct from 'array' then
        raise exception 'WORKFLOW_DEFINITION_NODES_INVALID' using errcode = '22023';
    end if;
    if jsonb_array_length(p_definition -> 'nodes') not between 2 and 50 then
        raise exception 'WORKFLOW_DEFINITION_NODE_COUNT_INVALID' using errcode = '22023';
    end if;

    select workflow_key into v_workflow_key
      from public.workflow_registry
     where organization_id = p_organization_id and id = p_workflow_registry_id
     for share;
    if not found then
        raise exception 'WORKFLOW_NOT_FOUND' using errcode = 'P0002';
    end if;
    if p_definition ->> 'workflow_key' is distinct from v_workflow_key then
        raise exception 'WORKFLOW_DEFINITION_KEY_MISMATCH' using errcode = '22023';
    end if;
    if not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin')
    ) then
        raise exception 'WORKFLOW_DEFINITION_FORBIDDEN' using errcode = '42501';
    end if;

    select id, definition_digest, definition
      into v_existing_id, v_existing_digest, v_existing_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id
       and workflow_registry_id = p_workflow_registry_id and version = p_version
     for update;
    if found then
        if v_existing_digest is distinct from p_definition_digest
           or v_existing_definition is distinct from p_definition then
            raise exception 'WORKFLOW_VERSION_IMMUTABLE' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.workflow_definition_versions (
        organization_id, workflow_registry_id, version,
        definition, definition_digest, created_by
    ) values (
        p_organization_id, p_workflow_registry_id, p_version,
        p_definition, p_definition_digest, p_actor_user_id
    )
    on conflict (organization_id, workflow_registry_id, version) do nothing
    returning id into v_id;

    if v_id is null then
        select id, definition_digest, definition
          into v_existing_id, v_existing_digest, v_existing_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id
           and workflow_registry_id = p_workflow_registry_id and version = p_version
         for update;
        if v_existing_digest is distinct from p_definition_digest
           or v_existing_definition is distinct from p_definition then
            raise exception 'WORKFLOW_VERSION_IMMUTABLE' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.definition.created',
        'workflow', v_workflow_key, 'success',
        jsonb_build_object('workflow_key', v_workflow_key, 'definition_version', p_version)
    );
    return v_id;
end;
$function$;

create or replace function public.create_workflow_run(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_definition_version_id uuid,
    p_trigger_kind text,
    p_trigger_ref text,
    p_actor_user_id uuid,
    p_idempotency_key_hash text,
    p_trigger_fingerprint text
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_workflow_key text;
    v_enabled boolean;
    v_roles text[];
    v_definition jsonb;
    v_existing_id uuid;
    v_existing_registry_id uuid;
    v_existing_definition_id uuid;
    v_existing_fingerprint text;
    v_run_id uuid;
    v_node jsonb;
begin
    if p_organization_id is null or p_workflow_registry_id is null
       or p_definition_version_id is null
       or p_trigger_kind is null or p_trigger_kind not in ('manual', 'event')
       or p_idempotency_key_hash is null
       or p_idempotency_key_hash !~ '^[0-9a-f]{64}$'
       or p_trigger_fingerprint is null
       or p_trigger_fingerprint !~ '^[0-9a-f]{64}$'
       or (p_trigger_ref is not null
           and p_trigger_ref !~ '^[A-Za-z0-9._:/@+-]{1,160}$') then
        raise exception 'WORKFLOW_RUN_INPUT_INVALID' using errcode = '22023';
    end if;

    select workflow_key, is_enabled, required_roles
      into v_workflow_key, v_enabled, v_roles
      from public.workflow_registry
     where organization_id = p_organization_id and id = p_workflow_registry_id
     for share;
    if not found or not v_enabled then
        raise exception 'WORKFLOW_NOT_ENABLED' using errcode = '42501';
    end if;

    select definition into v_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id
       and workflow_registry_id = p_workflow_registry_id
       and id = p_definition_version_id;
    if not found then
        raise exception 'WORKFLOW_DEFINITION_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_definition ->> 'trigger' is distinct from p_trigger_kind then
        raise exception 'WORKFLOW_TRIGGER_KIND_MISMATCH' using errcode = '22023';
    end if;

    if p_actor_user_id is not null and not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id and m.status = 'active'
           and (p_trigger_kind <> 'manual' or m.role = any(v_roles))
    ) then
        raise exception 'WORKFLOW_RUN_FORBIDDEN' using errcode = '42501';
    end if;
    if p_trigger_kind = 'manual' and p_actor_user_id is null then
        raise exception 'WORKFLOW_ACTOR_REQUIRED' using errcode = '42501';
    end if;

    select id, workflow_registry_id, definition_version_id, trigger_fingerprint
      into v_existing_id, v_existing_registry_id, v_existing_definition_id, v_existing_fingerprint
      from public.workflow_runs
     where organization_id = p_organization_id
       and idempotency_key_hash = p_idempotency_key_hash;
    if found then
        if v_existing_registry_id is distinct from p_workflow_registry_id
           or v_existing_definition_id is distinct from p_definition_version_id
           or v_existing_fingerprint is distinct from p_trigger_fingerprint then
            raise exception 'WORKFLOW_IDEMPOTENCY_CONFLICT' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.workflow_runs (
        organization_id, workflow_registry_id, definition_version_id,
        trigger_kind, trigger_ref, actor_user_id, idempotency_key_hash, trigger_fingerprint
    ) values (
        p_organization_id, p_workflow_registry_id, p_definition_version_id,
        p_trigger_kind, p_trigger_ref, p_actor_user_id, p_idempotency_key_hash,
        p_trigger_fingerprint
    )
    on conflict (organization_id, idempotency_key_hash) do nothing
    returning id into v_run_id;

    if v_run_id is null then
        select id, workflow_registry_id, definition_version_id, trigger_fingerprint
          into v_existing_id, v_existing_registry_id, v_existing_definition_id, v_existing_fingerprint
          from public.workflow_runs
         where organization_id = p_organization_id
           and idempotency_key_hash = p_idempotency_key_hash;
        if v_existing_registry_id is distinct from p_workflow_registry_id
           or v_existing_definition_id is distinct from p_definition_version_id
           or v_existing_fingerprint is distinct from p_trigger_fingerprint then
            raise exception 'WORKFLOW_IDEMPOTENCY_CONFLICT' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    for v_node in select value from jsonb_array_elements(v_definition -> 'nodes')
    loop
        if v_node ->> 'node_id' is null
           or coalesce(v_node ->> 'kind', '') not in (
               'condition', 'transform', 'agent.run', 'tool.execute', 'wait', 'terminal'
           )
           or jsonb_typeof(coalesce(v_node -> 'depends_on', '[]'::jsonb)) <> 'array' then
            raise exception 'WORKFLOW_DEFINITION_NODE_INVALID' using errcode = '22023';
        end if;
        insert into public.workflow_step_runs (
            organization_id, workflow_run_id, node_id, node_kind, depends_on
        ) values (
            p_organization_id, v_run_id, v_node ->> 'node_id',
            v_node ->> 'kind', coalesce(v_node -> 'depends_on', '[]'::jsonb)
        );
    end loop;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.admitted',
        'workflow_run', v_run_id::text, 'success',
        jsonb_build_object('workflow_key', v_workflow_key, 'status', 'queued')
    );
    return v_run_id;
end;
$function$;

create or replace function public.claim_workflow_step(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_seconds integer default 60
)
returns table (lease_generation bigint, attempt integer, lease_expires_at timestamptz)
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
    v_step public.workflow_step_runs%rowtype;
    v_definition jsonb;
    v_node jsonb;
begin
    if p_organization_id is null or p_workflow_run_id is null
       or p_node_id is null or p_lease_token is null
       or p_lease_seconds is null or p_lease_seconds not between 5 and 300 then
        raise exception 'WORKFLOW_CLAIM_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('queued', 'running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_CLAIMABLE' using errcode = '55000';
    end if;

    select definition into v_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id and id = v_run.definition_version_id;
    select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
     where value ->> 'node_id' = p_node_id;
    if not found then
        raise exception 'WORKFLOW_NODE_NOT_FOUND' using errcode = 'P0002';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found then
        raise exception 'WORKFLOW_STEP_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_step.status = 'running' then
        raise exception 'WORKFLOW_STEP_LEASE_REQUIRES_RECONCILIATION' using errcode = '55000';
    end if;
    if v_step.status <> 'pending' then
        raise exception 'WORKFLOW_STEP_NOT_READY' using errcode = '55000';
    end if;

    if exists (
        select 1
          from jsonb_array_elements(coalesce(v_node -> 'depends_on', '[]'::jsonb)) dependency
         where not exists (
            select 1 from public.workflow_step_runs dependency_run
             where dependency_run.organization_id = p_organization_id
               and dependency_run.workflow_run_id = p_workflow_run_id
               and dependency_run.node_id = dependency.value #>> '{}'
               and dependency_run.status = 'completed'
         )
    ) then
        raise exception 'WORKFLOW_STEP_DEPENDENCIES_NOT_READY' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'running', attempt = v_step.attempt + 1,
           lease_token = p_lease_token,
           lease_generation = v_step.lease_generation + 1,
           lease_expires_at = now() + make_interval(secs => p_lease_seconds),
           started_at = coalesce(started_at, now()), updated_at = now()
     where id = v_step.id
     returning * into v_step;

    update public.workflow_runs
       set status = 'running', started_at = coalesce(started_at, now()), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id, 'workflow.step.started',
        'workflow_step', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'node_id', p_node_id)
    );
    return query select v_step.lease_generation, v_step.attempt, v_step.lease_expires_at;
end;
$function$;

create or replace function public.complete_workflow_step(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_output_digest text default null,
    p_error_code text default null,
    p_output_ref text default null
)
returns text
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
    v_step public.workflow_step_runs%rowtype;
    v_definition jsonb;
    v_node jsonb;
    v_run_status text;
begin
    if p_status is null or p_status not in (
           'completed', 'failed', 'waiting', 'unknown_outcome', 'quarantined'
       )
       or p_organization_id is null or p_workflow_run_id is null or p_node_id is null
       or p_lease_token is null or p_lease_generation is null
       or (p_output_digest is not null and p_output_digest !~ '^[0-9a-f]{64}
           and (p_error_code is null or p_error_code !~ '^[A-Z0-9_]{1,96}$')) then
        raise exception 'WORKFLOW_COMPLETION_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_ACTIVE' using errcode = '55000';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found or v_step.status <> 'running'
       or v_step.lease_token <> p_lease_token
       or v_step.lease_generation <> p_lease_generation
       or v_step.lease_expires_at <= now() then
        raise exception 'WORKFLOW_STEP_LEASE_STALE' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = p_status, output_digest = p_output_digest,
           output_ref = p_output_ref, error_code = p_error_code,
           lease_token = null, lease_expires_at = null,
           finished_at = case when p_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = v_step.id;

    if p_status = 'failed' then
        v_run_status := 'failed';
    elsif p_status = 'unknown_outcome' then
        v_run_status := 'unknown_outcome';
    elsif p_status = 'quarantined' then
        v_run_status := 'quarantined';
    elsif p_status = 'waiting' then
        v_run_status := 'waiting';
    else
        select definition into v_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id and id = v_run.definition_version_id;
        select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
         where value ->> 'node_id' = p_node_id;
        if v_node ->> 'kind' = 'terminal'
           and v_node -> 'config' ->> 'outcome' = 'failure' then
            v_run_status := 'failed';
        elsif not exists (
            select 1 from public.workflow_step_runs s
             where s.organization_id = p_organization_id
               and s.workflow_run_id = p_workflow_run_id and s.status <> 'completed'
        ) then
            v_run_status := 'completed';
        else
            v_run_status := 'running';
        end if;
    end if;

    update public.workflow_runs
       set status = v_run_status,
           error_code = case when v_run_status in (
               'failed', 'unknown_outcome', 'quarantined'
           ) then p_error_code else null end,
           finished_at = case when v_run_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id,
        case when p_status = 'completed' then 'workflow.step.completed'
             when p_status = 'failed' then 'workflow.step.failed'
             else 'workflow.step.' || p_status end,
        'workflow_step', p_workflow_run_id::text,
        case when p_status in ('failed', 'unknown_outcome', 'quarantined')
             then 'failure' else 'success' end,
        jsonb_build_object(
            'run_id', p_workflow_run_id::text, 'node_id', p_node_id,
            'status', p_status, 'error_code', p_error_code
        )
    );

    if v_run_status in ('completed', 'failed', 'unknown_outcome', 'quarantined') then
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
        ) values (
            p_organization_id, v_run.actor_user_id,
            case when v_run_status = 'completed' then 'workflow.run.completed'
                 when v_run_status = 'failed' then 'workflow.run.failed'
                 when v_run_status = 'quarantined' then 'workflow.run.quarantined'
                 else 'workflow.run.unknown_outcome' end,
            'workflow_run', p_workflow_run_id::text,
            case when v_run_status = 'completed' then 'success' else 'failure' end,
            jsonb_build_object('run_id', p_workflow_run_id::text, 'status', v_run_status)
        );
    end if;
    return v_run_status;
end;
$function$;

create or replace function public.cancel_workflow_run(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_actor_user_id uuid
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
begin
    if p_actor_user_id is null or not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'WORKFLOW_CANCEL_FORBIDDEN' using errcode = '42501';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found then
        raise exception 'WORKFLOW_RUN_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_run.status in ('completed', 'failed', 'cancelled', 'unknown_outcome', 'quarantined') then
        return false;
    end if;
    if exists (
        select 1 from public.workflow_step_runs s
         where s.organization_id = p_organization_id
           and s.workflow_run_id = p_workflow_run_id and s.status = 'running'
    ) then
        raise exception 'WORKFLOW_CANCEL_REQUIRES_COOPERATIVE_STOP' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and status in ('pending', 'waiting');
    update public.workflow_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.cancelled',
        'workflow_run', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'status', 'cancelled')
    );
    return true;
end;
$function$;

revoke all on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    from public, anon, authenticated, service_role;
revoke all on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    from public, anon, authenticated, service_role;
revoke all on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.cancel_workflow_run(uuid, uuid, uuid)
    from public, anon, authenticated, service_role;

grant execute on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    to service_role;
grant execute on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    to service_role;
grant execute on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    to service_role;
grant execute on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    to service_role;
grant execute on function public.cancel_workflow_run(uuid, uuid, uuid)
    to service_role;

commit;
),
    error_code text check (error_code is null or error_code ~ '^[A-Z0-9_]{1,96}$'),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    started_at timestamptz,
    finished_at timestamptz,
    unique (workflow_run_id, node_id),
    foreign key (organization_id, workflow_run_id)
        references public.workflow_runs (organization_id, id) on delete cascade,
    check (
        (status = 'running' and lease_token is not null and lease_expires_at is not null)
        or (status <> 'running' and lease_token is null and lease_expires_at is null)
    )
);

create index workflow_runs_org_status_created_idx
    on public.workflow_runs (organization_id, status, created_at);
create index workflow_step_runs_claim_idx
    on public.workflow_step_runs (status, created_at);
create index workflow_step_runs_org_run_status_idx
    on public.workflow_step_runs (organization_id, workflow_run_id, status);

alter table public.workflow_definition_versions enable row level security;
alter table public.workflow_definition_versions force row level security;
alter table public.workflow_runs enable row level security;
alter table public.workflow_runs force row level security;
alter table public.workflow_step_runs enable row level security;
alter table public.workflow_step_runs force row level security;

create policy workflow_definition_versions_select_member
    on public.workflow_definition_versions for select to authenticated
    using (private.is_org_member(organization_id));
create policy workflow_runs_select_member
    on public.workflow_runs for select to authenticated
    using (private.is_org_member(organization_id));
create policy workflow_step_runs_select_member
    on public.workflow_step_runs for select to authenticated
    using (private.is_org_member(organization_id));

revoke all on public.workflow_definition_versions, public.workflow_runs,
    public.workflow_step_runs from public, anon, authenticated, service_role;
grant select on public.workflow_definition_versions, public.workflow_runs,
    public.workflow_step_runs to authenticated, service_role;

create or replace function public.create_workflow_definition_version(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_version integer,
    p_definition jsonb,
    p_definition_digest text,
    p_actor_user_id uuid
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_workflow_key text;
    v_existing_id uuid;
    v_existing_digest text;
    v_existing_definition jsonb;
    v_id uuid;
begin
    if p_organization_id is null or p_workflow_registry_id is null
       or p_actor_user_id is null or p_version is null or p_version < 1
       or p_definition is null or jsonb_typeof(p_definition) <> 'object'
       or octet_length(p_definition::text) > 65536
       or p_definition ->> 'version' is distinct from p_version::text
       or p_definition ->> 'schema_version' is distinct from '1'
       or p_definition_digest is null
       or p_definition_digest !~ '^[0-9a-f]{64}$' then
        raise exception 'WORKFLOW_DEFINITION_INVALID' using errcode = '22023';
    end if;
    if jsonb_typeof(p_definition -> 'nodes') is distinct from 'array' then
        raise exception 'WORKFLOW_DEFINITION_NODES_INVALID' using errcode = '22023';
    end if;
    if jsonb_array_length(p_definition -> 'nodes') not between 2 and 50 then
        raise exception 'WORKFLOW_DEFINITION_NODE_COUNT_INVALID' using errcode = '22023';
    end if;

    select workflow_key into v_workflow_key
      from public.workflow_registry
     where organization_id = p_organization_id and id = p_workflow_registry_id
     for share;
    if not found then
        raise exception 'WORKFLOW_NOT_FOUND' using errcode = 'P0002';
    end if;
    if p_definition ->> 'workflow_key' is distinct from v_workflow_key then
        raise exception 'WORKFLOW_DEFINITION_KEY_MISMATCH' using errcode = '22023';
    end if;
    if not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin')
    ) then
        raise exception 'WORKFLOW_DEFINITION_FORBIDDEN' using errcode = '42501';
    end if;

    select id, definition_digest, definition
      into v_existing_id, v_existing_digest, v_existing_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id
       and workflow_registry_id = p_workflow_registry_id and version = p_version
     for update;
    if found then
        if v_existing_digest is distinct from p_definition_digest
           or v_existing_definition is distinct from p_definition then
            raise exception 'WORKFLOW_VERSION_IMMUTABLE' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.workflow_definition_versions (
        organization_id, workflow_registry_id, version,
        definition, definition_digest, created_by
    ) values (
        p_organization_id, p_workflow_registry_id, p_version,
        p_definition, p_definition_digest, p_actor_user_id
    )
    on conflict (organization_id, workflow_registry_id, version) do nothing
    returning id into v_id;

    if v_id is null then
        select id, definition_digest, definition
          into v_existing_id, v_existing_digest, v_existing_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id
           and workflow_registry_id = p_workflow_registry_id and version = p_version
         for update;
        if v_existing_digest is distinct from p_definition_digest
           or v_existing_definition is distinct from p_definition then
            raise exception 'WORKFLOW_VERSION_IMMUTABLE' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.definition.created',
        'workflow', v_workflow_key, 'success',
        jsonb_build_object('workflow_key', v_workflow_key, 'definition_version', p_version)
    );
    return v_id;
end;
$function$;

create or replace function public.create_workflow_run(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_definition_version_id uuid,
    p_trigger_kind text,
    p_trigger_ref text,
    p_actor_user_id uuid,
    p_idempotency_key_hash text,
    p_trigger_fingerprint text
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_workflow_key text;
    v_enabled boolean;
    v_roles text[];
    v_definition jsonb;
    v_existing_id uuid;
    v_existing_registry_id uuid;
    v_existing_definition_id uuid;
    v_existing_fingerprint text;
    v_run_id uuid;
    v_node jsonb;
begin
    if p_organization_id is null or p_workflow_registry_id is null
       or p_definition_version_id is null
       or p_trigger_kind is null or p_trigger_kind not in ('manual', 'event')
       or p_idempotency_key_hash is null
       or p_idempotency_key_hash !~ '^[0-9a-f]{64}$'
       or p_trigger_fingerprint is null
       or p_trigger_fingerprint !~ '^[0-9a-f]{64}$'
       or (p_trigger_ref is not null
           and p_trigger_ref !~ '^[A-Za-z0-9._:/@+-]{1,160}$') then
        raise exception 'WORKFLOW_RUN_INPUT_INVALID' using errcode = '22023';
    end if;

    select workflow_key, is_enabled, required_roles
      into v_workflow_key, v_enabled, v_roles
      from public.workflow_registry
     where organization_id = p_organization_id and id = p_workflow_registry_id
     for share;
    if not found or not v_enabled then
        raise exception 'WORKFLOW_NOT_ENABLED' using errcode = '42501';
    end if;

    select definition into v_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id
       and workflow_registry_id = p_workflow_registry_id
       and id = p_definition_version_id;
    if not found then
        raise exception 'WORKFLOW_DEFINITION_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_definition ->> 'trigger' is distinct from p_trigger_kind then
        raise exception 'WORKFLOW_TRIGGER_KIND_MISMATCH' using errcode = '22023';
    end if;

    if p_actor_user_id is not null and not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id and m.status = 'active'
           and (p_trigger_kind <> 'manual' or m.role = any(v_roles))
    ) then
        raise exception 'WORKFLOW_RUN_FORBIDDEN' using errcode = '42501';
    end if;
    if p_trigger_kind = 'manual' and p_actor_user_id is null then
        raise exception 'WORKFLOW_ACTOR_REQUIRED' using errcode = '42501';
    end if;

    select id, workflow_registry_id, definition_version_id, trigger_fingerprint
      into v_existing_id, v_existing_registry_id, v_existing_definition_id, v_existing_fingerprint
      from public.workflow_runs
     where organization_id = p_organization_id
       and idempotency_key_hash = p_idempotency_key_hash;
    if found then
        if v_existing_registry_id is distinct from p_workflow_registry_id
           or v_existing_definition_id is distinct from p_definition_version_id
           or v_existing_fingerprint is distinct from p_trigger_fingerprint then
            raise exception 'WORKFLOW_IDEMPOTENCY_CONFLICT' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.workflow_runs (
        organization_id, workflow_registry_id, definition_version_id,
        trigger_kind, trigger_ref, actor_user_id, idempotency_key_hash, trigger_fingerprint
    ) values (
        p_organization_id, p_workflow_registry_id, p_definition_version_id,
        p_trigger_kind, p_trigger_ref, p_actor_user_id, p_idempotency_key_hash,
        p_trigger_fingerprint
    )
    on conflict (organization_id, idempotency_key_hash) do nothing
    returning id into v_run_id;

    if v_run_id is null then
        select id, workflow_registry_id, definition_version_id, trigger_fingerprint
          into v_existing_id, v_existing_registry_id, v_existing_definition_id, v_existing_fingerprint
          from public.workflow_runs
         where organization_id = p_organization_id
           and idempotency_key_hash = p_idempotency_key_hash;
        if v_existing_registry_id is distinct from p_workflow_registry_id
           or v_existing_definition_id is distinct from p_definition_version_id
           or v_existing_fingerprint is distinct from p_trigger_fingerprint then
            raise exception 'WORKFLOW_IDEMPOTENCY_CONFLICT' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    for v_node in select value from jsonb_array_elements(v_definition -> 'nodes')
    loop
        if v_node ->> 'node_id' is null
           or coalesce(v_node ->> 'kind', '') not in (
               'condition', 'transform', 'agent.run', 'tool.execute', 'wait', 'terminal'
           )
           or jsonb_typeof(coalesce(v_node -> 'depends_on', '[]'::jsonb)) <> 'array' then
            raise exception 'WORKFLOW_DEFINITION_NODE_INVALID' using errcode = '22023';
        end if;
        insert into public.workflow_step_runs (
            organization_id, workflow_run_id, node_id, node_kind, depends_on
        ) values (
            p_organization_id, v_run_id, v_node ->> 'node_id',
            v_node ->> 'kind', coalesce(v_node -> 'depends_on', '[]'::jsonb)
        );
    end loop;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.admitted',
        'workflow_run', v_run_id::text, 'success',
        jsonb_build_object('workflow_key', v_workflow_key, 'status', 'queued')
    );
    return v_run_id;
end;
$function$;

create or replace function public.claim_workflow_step(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_seconds integer default 60
)
returns table (lease_generation bigint, attempt integer, lease_expires_at timestamptz)
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
    v_step public.workflow_step_runs%rowtype;
    v_definition jsonb;
    v_node jsonb;
begin
    if p_organization_id is null or p_workflow_run_id is null
       or p_node_id is null or p_lease_token is null
       or p_lease_seconds is null or p_lease_seconds not between 5 and 300 then
        raise exception 'WORKFLOW_CLAIM_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('queued', 'running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_CLAIMABLE' using errcode = '55000';
    end if;

    select definition into v_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id and id = v_run.definition_version_id;
    select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
     where value ->> 'node_id' = p_node_id;
    if not found then
        raise exception 'WORKFLOW_NODE_NOT_FOUND' using errcode = 'P0002';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found then
        raise exception 'WORKFLOW_STEP_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_step.status = 'running' then
        raise exception 'WORKFLOW_STEP_LEASE_REQUIRES_RECONCILIATION' using errcode = '55000';
    end if;
    if v_step.status <> 'pending' then
        raise exception 'WORKFLOW_STEP_NOT_READY' using errcode = '55000';
    end if;

    if exists (
        select 1
          from jsonb_array_elements(coalesce(v_node -> 'depends_on', '[]'::jsonb)) dependency
         where not exists (
            select 1 from public.workflow_step_runs dependency_run
             where dependency_run.organization_id = p_organization_id
               and dependency_run.workflow_run_id = p_workflow_run_id
               and dependency_run.node_id = dependency.value #>> '{}'
               and dependency_run.status = 'completed'
         )
    ) then
        raise exception 'WORKFLOW_STEP_DEPENDENCIES_NOT_READY' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'running', attempt = v_step.attempt + 1,
           lease_token = p_lease_token,
           lease_generation = v_step.lease_generation + 1,
           lease_expires_at = now() + make_interval(secs => p_lease_seconds),
           started_at = coalesce(started_at, now()), updated_at = now()
     where id = v_step.id
     returning * into v_step;

    update public.workflow_runs
       set status = 'running', started_at = coalesce(started_at, now()), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id, 'workflow.step.started',
        'workflow_step', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'node_id', p_node_id)
    );
    return query select v_step.lease_generation, v_step.attempt, v_step.lease_expires_at;
end;
$function$;

create or replace function public.complete_workflow_step(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_output_digest text default null,
    p_error_code text default null,
    p_output_ref text default null
)
returns text
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
    v_step public.workflow_step_runs%rowtype;
    v_definition jsonb;
    v_node jsonb;
    v_run_status text;
begin
    if p_status is null or p_status not in (
           'completed', 'failed', 'waiting', 'unknown_outcome', 'quarantined'
       )
       or p_organization_id is null or p_workflow_run_id is null or p_node_id is null
       or p_lease_token is null or p_lease_generation is null
       or (p_output_digest is not null and p_output_digest !~ '^[0-9a-f]{64}$')
       or (p_status in ('failed', 'unknown_outcome', 'quarantined')
           and (p_error_code is null or p_error_code !~ '^[A-Z0-9_]{1,96}$')) then
        raise exception 'WORKFLOW_COMPLETION_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_ACTIVE' using errcode = '55000';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found or v_step.status <> 'running'
       or v_step.lease_token <> p_lease_token
       or v_step.lease_generation <> p_lease_generation
       or v_step.lease_expires_at <= now() then
        raise exception 'WORKFLOW_STEP_LEASE_STALE' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = p_status, output_digest = p_output_digest,
           output_ref = p_output_ref, error_code = p_error_code,
           lease_token = null, lease_expires_at = null,
           finished_at = case when p_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = v_step.id;

    if p_status = 'failed' then
        v_run_status := 'failed';
    elsif p_status = 'unknown_outcome' then
        v_run_status := 'unknown_outcome';
    elsif p_status = 'quarantined' then
        v_run_status := 'quarantined';
    elsif p_status = 'waiting' then
        v_run_status := 'waiting';
    else
        select definition into v_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id and id = v_run.definition_version_id;
        select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
         where value ->> 'node_id' = p_node_id;
        if v_node ->> 'kind' = 'terminal'
           and v_node -> 'config' ->> 'outcome' = 'failure' then
            v_run_status := 'failed';
        elsif not exists (
            select 1 from public.workflow_step_runs s
             where s.organization_id = p_organization_id
               and s.workflow_run_id = p_workflow_run_id and s.status <> 'completed'
        ) then
            v_run_status := 'completed';
        else
            v_run_status := 'running';
        end if;
    end if;

    update public.workflow_runs
       set status = v_run_status,
           error_code = case when v_run_status in (
               'failed', 'unknown_outcome', 'quarantined'
           ) then p_error_code else null end,
           finished_at = case when v_run_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id,
        case when p_status = 'completed' then 'workflow.step.completed'
             when p_status = 'failed' then 'workflow.step.failed'
             else 'workflow.step.' || p_status end,
        'workflow_step', p_workflow_run_id::text,
        case when p_status in ('failed', 'unknown_outcome', 'quarantined')
             then 'failure' else 'success' end,
        jsonb_build_object(
            'run_id', p_workflow_run_id::text, 'node_id', p_node_id,
            'status', p_status, 'error_code', p_error_code
        )
    );

    if v_run_status in ('completed', 'failed', 'unknown_outcome', 'quarantined') then
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
        ) values (
            p_organization_id, v_run.actor_user_id,
            case when v_run_status = 'completed' then 'workflow.run.completed'
                 when v_run_status = 'failed' then 'workflow.run.failed'
                 when v_run_status = 'quarantined' then 'workflow.run.quarantined'
                 else 'workflow.run.unknown_outcome' end,
            'workflow_run', p_workflow_run_id::text,
            case when v_run_status = 'completed' then 'success' else 'failure' end,
            jsonb_build_object('run_id', p_workflow_run_id::text, 'status', v_run_status)
        );
    end if;
    return v_run_status;
end;
$function$;

create or replace function public.cancel_workflow_run(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_actor_user_id uuid
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
begin
    if p_actor_user_id is null or not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'WORKFLOW_CANCEL_FORBIDDEN' using errcode = '42501';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found then
        raise exception 'WORKFLOW_RUN_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_run.status in ('completed', 'failed', 'cancelled', 'unknown_outcome', 'quarantined') then
        return false;
    end if;
    if exists (
        select 1 from public.workflow_step_runs s
         where s.organization_id = p_organization_id
           and s.workflow_run_id = p_workflow_run_id and s.status = 'running'
    ) then
        raise exception 'WORKFLOW_CANCEL_REQUIRES_COOPERATIVE_STOP' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and status in ('pending', 'waiting');
    update public.workflow_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.cancelled',
        'workflow_run', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'status', 'cancelled')
    );
    return true;
end;
$function$;

revoke all on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    from public, anon, authenticated, service_role;
revoke all on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    from public, anon, authenticated, service_role;
revoke all on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.cancel_workflow_run(uuid, uuid, uuid)
    from public, anon, authenticated, service_role;

grant execute on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    to service_role;
grant execute on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    to service_role;
grant execute on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    to service_role;
grant execute on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    to service_role;
grant execute on function public.cancel_workflow_run(uuid, uuid, uuid)
    to service_role;

commit;
)
       or (p_output_ref is not null and p_output_ref !~ '^[A-Za-z0-9._:/-]{1,512}
           and (p_error_code is null or p_error_code !~ '^[A-Z0-9_]{1,96}$')) then
        raise exception 'WORKFLOW_COMPLETION_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_ACTIVE' using errcode = '55000';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found or v_step.status <> 'running'
       or v_step.lease_token <> p_lease_token
       or v_step.lease_generation <> p_lease_generation
       or v_step.lease_expires_at <= now() then
        raise exception 'WORKFLOW_STEP_LEASE_STALE' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = p_status, output_digest = p_output_digest,
           output_ref = p_output_ref, error_code = p_error_code,
           lease_token = null, lease_expires_at = null,
           finished_at = case when p_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = v_step.id;

    if p_status = 'failed' then
        v_run_status := 'failed';
    elsif p_status = 'unknown_outcome' then
        v_run_status := 'unknown_outcome';
    elsif p_status = 'quarantined' then
        v_run_status := 'quarantined';
    elsif p_status = 'waiting' then
        v_run_status := 'waiting';
    else
        select definition into v_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id and id = v_run.definition_version_id;
        select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
         where value ->> 'node_id' = p_node_id;
        if v_node ->> 'kind' = 'terminal'
           and v_node -> 'config' ->> 'outcome' = 'failure' then
            v_run_status := 'failed';
        elsif not exists (
            select 1 from public.workflow_step_runs s
             where s.organization_id = p_organization_id
               and s.workflow_run_id = p_workflow_run_id and s.status <> 'completed'
        ) then
            v_run_status := 'completed';
        else
            v_run_status := 'running';
        end if;
    end if;

    update public.workflow_runs
       set status = v_run_status,
           error_code = case when v_run_status in (
               'failed', 'unknown_outcome', 'quarantined'
           ) then p_error_code else null end,
           finished_at = case when v_run_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id,
        case when p_status = 'completed' then 'workflow.step.completed'
             when p_status = 'failed' then 'workflow.step.failed'
             else 'workflow.step.' || p_status end,
        'workflow_step', p_workflow_run_id::text,
        case when p_status in ('failed', 'unknown_outcome', 'quarantined')
             then 'failure' else 'success' end,
        jsonb_build_object(
            'run_id', p_workflow_run_id::text, 'node_id', p_node_id,
            'status', p_status, 'error_code', p_error_code
        )
    );

    if v_run_status in ('completed', 'failed', 'unknown_outcome', 'quarantined') then
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
        ) values (
            p_organization_id, v_run.actor_user_id,
            case when v_run_status = 'completed' then 'workflow.run.completed'
                 when v_run_status = 'failed' then 'workflow.run.failed'
                 when v_run_status = 'quarantined' then 'workflow.run.quarantined'
                 else 'workflow.run.unknown_outcome' end,
            'workflow_run', p_workflow_run_id::text,
            case when v_run_status = 'completed' then 'success' else 'failure' end,
            jsonb_build_object('run_id', p_workflow_run_id::text, 'status', v_run_status)
        );
    end if;
    return v_run_status;
end;
$function$;

create or replace function public.cancel_workflow_run(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_actor_user_id uuid
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
begin
    if p_actor_user_id is null or not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'WORKFLOW_CANCEL_FORBIDDEN' using errcode = '42501';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found then
        raise exception 'WORKFLOW_RUN_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_run.status in ('completed', 'failed', 'cancelled', 'unknown_outcome', 'quarantined') then
        return false;
    end if;
    if exists (
        select 1 from public.workflow_step_runs s
         where s.organization_id = p_organization_id
           and s.workflow_run_id = p_workflow_run_id and s.status = 'running'
    ) then
        raise exception 'WORKFLOW_CANCEL_REQUIRES_COOPERATIVE_STOP' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and status in ('pending', 'waiting');
    update public.workflow_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.cancelled',
        'workflow_run', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'status', 'cancelled')
    );
    return true;
end;
$function$;

revoke all on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    from public, anon, authenticated, service_role;
revoke all on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    from public, anon, authenticated, service_role;
revoke all on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.cancel_workflow_run(uuid, uuid, uuid)
    from public, anon, authenticated, service_role;

grant execute on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    to service_role;
grant execute on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    to service_role;
grant execute on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    to service_role;
grant execute on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    to service_role;
grant execute on function public.cancel_workflow_run(uuid, uuid, uuid)
    to service_role;

commit;
),
    error_code text check (error_code is null or error_code ~ '^[A-Z0-9_]{1,96}$'),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    started_at timestamptz,
    finished_at timestamptz,
    unique (workflow_run_id, node_id),
    foreign key (organization_id, workflow_run_id)
        references public.workflow_runs (organization_id, id) on delete cascade,
    check (
        (status = 'running' and lease_token is not null and lease_expires_at is not null)
        or (status <> 'running' and lease_token is null and lease_expires_at is null)
    )
);

create index workflow_runs_org_status_created_idx
    on public.workflow_runs (organization_id, status, created_at);
create index workflow_step_runs_claim_idx
    on public.workflow_step_runs (status, created_at);
create index workflow_step_runs_org_run_status_idx
    on public.workflow_step_runs (organization_id, workflow_run_id, status);

alter table public.workflow_definition_versions enable row level security;
alter table public.workflow_definition_versions force row level security;
alter table public.workflow_runs enable row level security;
alter table public.workflow_runs force row level security;
alter table public.workflow_step_runs enable row level security;
alter table public.workflow_step_runs force row level security;

create policy workflow_definition_versions_select_member
    on public.workflow_definition_versions for select to authenticated
    using (private.is_org_member(organization_id));
create policy workflow_runs_select_member
    on public.workflow_runs for select to authenticated
    using (private.is_org_member(organization_id));
create policy workflow_step_runs_select_member
    on public.workflow_step_runs for select to authenticated
    using (private.is_org_member(organization_id));

revoke all on public.workflow_definition_versions, public.workflow_runs,
    public.workflow_step_runs from public, anon, authenticated, service_role;
grant select on public.workflow_definition_versions, public.workflow_runs,
    public.workflow_step_runs to authenticated, service_role;

create or replace function public.create_workflow_definition_version(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_version integer,
    p_definition jsonb,
    p_definition_digest text,
    p_actor_user_id uuid
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_workflow_key text;
    v_existing_id uuid;
    v_existing_digest text;
    v_existing_definition jsonb;
    v_id uuid;
begin
    if p_organization_id is null or p_workflow_registry_id is null
       or p_actor_user_id is null or p_version is null or p_version < 1
       or p_definition is null or jsonb_typeof(p_definition) <> 'object'
       or octet_length(p_definition::text) > 65536
       or p_definition ->> 'version' is distinct from p_version::text
       or p_definition ->> 'schema_version' is distinct from '1'
       or p_definition_digest is null
       or p_definition_digest !~ '^[0-9a-f]{64}$' then
        raise exception 'WORKFLOW_DEFINITION_INVALID' using errcode = '22023';
    end if;
    if jsonb_typeof(p_definition -> 'nodes') is distinct from 'array' then
        raise exception 'WORKFLOW_DEFINITION_NODES_INVALID' using errcode = '22023';
    end if;
    if jsonb_array_length(p_definition -> 'nodes') not between 2 and 50 then
        raise exception 'WORKFLOW_DEFINITION_NODE_COUNT_INVALID' using errcode = '22023';
    end if;

    select workflow_key into v_workflow_key
      from public.workflow_registry
     where organization_id = p_organization_id and id = p_workflow_registry_id
     for share;
    if not found then
        raise exception 'WORKFLOW_NOT_FOUND' using errcode = 'P0002';
    end if;
    if p_definition ->> 'workflow_key' is distinct from v_workflow_key then
        raise exception 'WORKFLOW_DEFINITION_KEY_MISMATCH' using errcode = '22023';
    end if;
    if not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin')
    ) then
        raise exception 'WORKFLOW_DEFINITION_FORBIDDEN' using errcode = '42501';
    end if;

    select id, definition_digest, definition
      into v_existing_id, v_existing_digest, v_existing_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id
       and workflow_registry_id = p_workflow_registry_id and version = p_version
     for update;
    if found then
        if v_existing_digest is distinct from p_definition_digest
           or v_existing_definition is distinct from p_definition then
            raise exception 'WORKFLOW_VERSION_IMMUTABLE' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.workflow_definition_versions (
        organization_id, workflow_registry_id, version,
        definition, definition_digest, created_by
    ) values (
        p_organization_id, p_workflow_registry_id, p_version,
        p_definition, p_definition_digest, p_actor_user_id
    )
    on conflict (organization_id, workflow_registry_id, version) do nothing
    returning id into v_id;

    if v_id is null then
        select id, definition_digest, definition
          into v_existing_id, v_existing_digest, v_existing_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id
           and workflow_registry_id = p_workflow_registry_id and version = p_version
         for update;
        if v_existing_digest is distinct from p_definition_digest
           or v_existing_definition is distinct from p_definition then
            raise exception 'WORKFLOW_VERSION_IMMUTABLE' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.definition.created',
        'workflow', v_workflow_key, 'success',
        jsonb_build_object('workflow_key', v_workflow_key, 'definition_version', p_version)
    );
    return v_id;
end;
$function$;

create or replace function public.create_workflow_run(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_definition_version_id uuid,
    p_trigger_kind text,
    p_trigger_ref text,
    p_actor_user_id uuid,
    p_idempotency_key_hash text,
    p_trigger_fingerprint text
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_workflow_key text;
    v_enabled boolean;
    v_roles text[];
    v_definition jsonb;
    v_existing_id uuid;
    v_existing_registry_id uuid;
    v_existing_definition_id uuid;
    v_existing_fingerprint text;
    v_run_id uuid;
    v_node jsonb;
begin
    if p_organization_id is null or p_workflow_registry_id is null
       or p_definition_version_id is null
       or p_trigger_kind is null or p_trigger_kind not in ('manual', 'event')
       or p_idempotency_key_hash is null
       or p_idempotency_key_hash !~ '^[0-9a-f]{64}$'
       or p_trigger_fingerprint is null
       or p_trigger_fingerprint !~ '^[0-9a-f]{64}$'
       or (p_trigger_ref is not null
           and p_trigger_ref !~ '^[A-Za-z0-9._:/@+-]{1,160}$') then
        raise exception 'WORKFLOW_RUN_INPUT_INVALID' using errcode = '22023';
    end if;

    select workflow_key, is_enabled, required_roles
      into v_workflow_key, v_enabled, v_roles
      from public.workflow_registry
     where organization_id = p_organization_id and id = p_workflow_registry_id
     for share;
    if not found or not v_enabled then
        raise exception 'WORKFLOW_NOT_ENABLED' using errcode = '42501';
    end if;

    select definition into v_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id
       and workflow_registry_id = p_workflow_registry_id
       and id = p_definition_version_id;
    if not found then
        raise exception 'WORKFLOW_DEFINITION_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_definition ->> 'trigger' is distinct from p_trigger_kind then
        raise exception 'WORKFLOW_TRIGGER_KIND_MISMATCH' using errcode = '22023';
    end if;

    if p_actor_user_id is not null and not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id and m.status = 'active'
           and (p_trigger_kind <> 'manual' or m.role = any(v_roles))
    ) then
        raise exception 'WORKFLOW_RUN_FORBIDDEN' using errcode = '42501';
    end if;
    if p_trigger_kind = 'manual' and p_actor_user_id is null then
        raise exception 'WORKFLOW_ACTOR_REQUIRED' using errcode = '42501';
    end if;

    select id, workflow_registry_id, definition_version_id, trigger_fingerprint
      into v_existing_id, v_existing_registry_id, v_existing_definition_id, v_existing_fingerprint
      from public.workflow_runs
     where organization_id = p_organization_id
       and idempotency_key_hash = p_idempotency_key_hash;
    if found then
        if v_existing_registry_id is distinct from p_workflow_registry_id
           or v_existing_definition_id is distinct from p_definition_version_id
           or v_existing_fingerprint is distinct from p_trigger_fingerprint then
            raise exception 'WORKFLOW_IDEMPOTENCY_CONFLICT' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.workflow_runs (
        organization_id, workflow_registry_id, definition_version_id,
        trigger_kind, trigger_ref, actor_user_id, idempotency_key_hash, trigger_fingerprint
    ) values (
        p_organization_id, p_workflow_registry_id, p_definition_version_id,
        p_trigger_kind, p_trigger_ref, p_actor_user_id, p_idempotency_key_hash,
        p_trigger_fingerprint
    )
    on conflict (organization_id, idempotency_key_hash) do nothing
    returning id into v_run_id;

    if v_run_id is null then
        select id, workflow_registry_id, definition_version_id, trigger_fingerprint
          into v_existing_id, v_existing_registry_id, v_existing_definition_id, v_existing_fingerprint
          from public.workflow_runs
         where organization_id = p_organization_id
           and idempotency_key_hash = p_idempotency_key_hash;
        if v_existing_registry_id is distinct from p_workflow_registry_id
           or v_existing_definition_id is distinct from p_definition_version_id
           or v_existing_fingerprint is distinct from p_trigger_fingerprint then
            raise exception 'WORKFLOW_IDEMPOTENCY_CONFLICT' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    for v_node in select value from jsonb_array_elements(v_definition -> 'nodes')
    loop
        if v_node ->> 'node_id' is null
           or coalesce(v_node ->> 'kind', '') not in (
               'condition', 'transform', 'agent.run', 'tool.execute', 'wait', 'terminal'
           )
           or jsonb_typeof(coalesce(v_node -> 'depends_on', '[]'::jsonb)) <> 'array' then
            raise exception 'WORKFLOW_DEFINITION_NODE_INVALID' using errcode = '22023';
        end if;
        insert into public.workflow_step_runs (
            organization_id, workflow_run_id, node_id, node_kind, depends_on
        ) values (
            p_organization_id, v_run_id, v_node ->> 'node_id',
            v_node ->> 'kind', coalesce(v_node -> 'depends_on', '[]'::jsonb)
        );
    end loop;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.admitted',
        'workflow_run', v_run_id::text, 'success',
        jsonb_build_object('workflow_key', v_workflow_key, 'status', 'queued')
    );
    return v_run_id;
end;
$function$;

create or replace function public.claim_workflow_step(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_seconds integer default 60
)
returns table (lease_generation bigint, attempt integer, lease_expires_at timestamptz)
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
    v_step public.workflow_step_runs%rowtype;
    v_definition jsonb;
    v_node jsonb;
begin
    if p_organization_id is null or p_workflow_run_id is null
       or p_node_id is null or p_lease_token is null
       or p_lease_seconds is null or p_lease_seconds not between 5 and 300 then
        raise exception 'WORKFLOW_CLAIM_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('queued', 'running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_CLAIMABLE' using errcode = '55000';
    end if;

    select definition into v_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id and id = v_run.definition_version_id;
    select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
     where value ->> 'node_id' = p_node_id;
    if not found then
        raise exception 'WORKFLOW_NODE_NOT_FOUND' using errcode = 'P0002';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found then
        raise exception 'WORKFLOW_STEP_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_step.status = 'running' then
        raise exception 'WORKFLOW_STEP_LEASE_REQUIRES_RECONCILIATION' using errcode = '55000';
    end if;
    if v_step.status <> 'pending' then
        raise exception 'WORKFLOW_STEP_NOT_READY' using errcode = '55000';
    end if;

    if exists (
        select 1
          from jsonb_array_elements(coalesce(v_node -> 'depends_on', '[]'::jsonb)) dependency
         where not exists (
            select 1 from public.workflow_step_runs dependency_run
             where dependency_run.organization_id = p_organization_id
               and dependency_run.workflow_run_id = p_workflow_run_id
               and dependency_run.node_id = dependency.value #>> '{}'
               and dependency_run.status = 'completed'
         )
    ) then
        raise exception 'WORKFLOW_STEP_DEPENDENCIES_NOT_READY' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'running', attempt = v_step.attempt + 1,
           lease_token = p_lease_token,
           lease_generation = v_step.lease_generation + 1,
           lease_expires_at = now() + make_interval(secs => p_lease_seconds),
           started_at = coalesce(started_at, now()), updated_at = now()
     where id = v_step.id
     returning * into v_step;

    update public.workflow_runs
       set status = 'running', started_at = coalesce(started_at, now()), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id, 'workflow.step.started',
        'workflow_step', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'node_id', p_node_id)
    );
    return query select v_step.lease_generation, v_step.attempt, v_step.lease_expires_at;
end;
$function$;

create or replace function public.complete_workflow_step(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_output_digest text default null,
    p_error_code text default null,
    p_output_ref text default null
)
returns text
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
    v_step public.workflow_step_runs%rowtype;
    v_definition jsonb;
    v_node jsonb;
    v_run_status text;
begin
    if p_status is null or p_status not in (
           'completed', 'failed', 'waiting', 'unknown_outcome', 'quarantined'
       )
       or p_organization_id is null or p_workflow_run_id is null or p_node_id is null
       or p_lease_token is null or p_lease_generation is null
       or (p_output_digest is not null and p_output_digest !~ '^[0-9a-f]{64}$')
       or (p_status in ('failed', 'unknown_outcome', 'quarantined')
           and (p_error_code is null or p_error_code !~ '^[A-Z0-9_]{1,96}$')) then
        raise exception 'WORKFLOW_COMPLETION_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_ACTIVE' using errcode = '55000';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found or v_step.status <> 'running'
       or v_step.lease_token <> p_lease_token
       or v_step.lease_generation <> p_lease_generation
       or v_step.lease_expires_at <= now() then
        raise exception 'WORKFLOW_STEP_LEASE_STALE' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = p_status, output_digest = p_output_digest,
           output_ref = p_output_ref, error_code = p_error_code,
           lease_token = null, lease_expires_at = null,
           finished_at = case when p_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = v_step.id;

    if p_status = 'failed' then
        v_run_status := 'failed';
    elsif p_status = 'unknown_outcome' then
        v_run_status := 'unknown_outcome';
    elsif p_status = 'quarantined' then
        v_run_status := 'quarantined';
    elsif p_status = 'waiting' then
        v_run_status := 'waiting';
    else
        select definition into v_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id and id = v_run.definition_version_id;
        select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
         where value ->> 'node_id' = p_node_id;
        if v_node ->> 'kind' = 'terminal'
           and v_node -> 'config' ->> 'outcome' = 'failure' then
            v_run_status := 'failed';
        elsif not exists (
            select 1 from public.workflow_step_runs s
             where s.organization_id = p_organization_id
               and s.workflow_run_id = p_workflow_run_id and s.status <> 'completed'
        ) then
            v_run_status := 'completed';
        else
            v_run_status := 'running';
        end if;
    end if;

    update public.workflow_runs
       set status = v_run_status,
           error_code = case when v_run_status in (
               'failed', 'unknown_outcome', 'quarantined'
           ) then p_error_code else null end,
           finished_at = case when v_run_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id,
        case when p_status = 'completed' then 'workflow.step.completed'
             when p_status = 'failed' then 'workflow.step.failed'
             else 'workflow.step.' || p_status end,
        'workflow_step', p_workflow_run_id::text,
        case when p_status in ('failed', 'unknown_outcome', 'quarantined')
             then 'failure' else 'success' end,
        jsonb_build_object(
            'run_id', p_workflow_run_id::text, 'node_id', p_node_id,
            'status', p_status, 'error_code', p_error_code
        )
    );

    if v_run_status in ('completed', 'failed', 'unknown_outcome', 'quarantined') then
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
        ) values (
            p_organization_id, v_run.actor_user_id,
            case when v_run_status = 'completed' then 'workflow.run.completed'
                 when v_run_status = 'failed' then 'workflow.run.failed'
                 when v_run_status = 'quarantined' then 'workflow.run.quarantined'
                 else 'workflow.run.unknown_outcome' end,
            'workflow_run', p_workflow_run_id::text,
            case when v_run_status = 'completed' then 'success' else 'failure' end,
            jsonb_build_object('run_id', p_workflow_run_id::text, 'status', v_run_status)
        );
    end if;
    return v_run_status;
end;
$function$;

create or replace function public.cancel_workflow_run(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_actor_user_id uuid
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
begin
    if p_actor_user_id is null or not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'WORKFLOW_CANCEL_FORBIDDEN' using errcode = '42501';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found then
        raise exception 'WORKFLOW_RUN_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_run.status in ('completed', 'failed', 'cancelled', 'unknown_outcome', 'quarantined') then
        return false;
    end if;
    if exists (
        select 1 from public.workflow_step_runs s
         where s.organization_id = p_organization_id
           and s.workflow_run_id = p_workflow_run_id and s.status = 'running'
    ) then
        raise exception 'WORKFLOW_CANCEL_REQUIRES_COOPERATIVE_STOP' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and status in ('pending', 'waiting');
    update public.workflow_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.cancelled',
        'workflow_run', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'status', 'cancelled')
    );
    return true;
end;
$function$;

revoke all on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    from public, anon, authenticated, service_role;
revoke all on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    from public, anon, authenticated, service_role;
revoke all on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.cancel_workflow_run(uuid, uuid, uuid)
    from public, anon, authenticated, service_role;

grant execute on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    to service_role;
grant execute on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    to service_role;
grant execute on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    to service_role;
grant execute on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    to service_role;
grant execute on function public.cancel_workflow_run(uuid, uuid, uuid)
    to service_role;

commit;
)
       or (p_status in ('failed', 'unknown_outcome', 'quarantined')
           and (p_error_code is null or p_error_code !~ '^[A-Z0-9_]{1,96}$')) then
        raise exception 'WORKFLOW_COMPLETION_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_ACTIVE' using errcode = '55000';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found or v_step.status <> 'running'
       or v_step.lease_token <> p_lease_token
       or v_step.lease_generation <> p_lease_generation
       or v_step.lease_expires_at <= now() then
        raise exception 'WORKFLOW_STEP_LEASE_STALE' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = p_status, output_digest = p_output_digest,
           output_ref = p_output_ref, error_code = p_error_code,
           lease_token = null, lease_expires_at = null,
           finished_at = case when p_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = v_step.id;

    if p_status = 'failed' then
        v_run_status := 'failed';
    elsif p_status = 'unknown_outcome' then
        v_run_status := 'unknown_outcome';
    elsif p_status = 'quarantined' then
        v_run_status := 'quarantined';
    elsif p_status = 'waiting' then
        v_run_status := 'waiting';
    else
        select definition into v_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id and id = v_run.definition_version_id;
        select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
         where value ->> 'node_id' = p_node_id;
        if v_node ->> 'kind' = 'terminal'
           and v_node -> 'config' ->> 'outcome' = 'failure' then
            v_run_status := 'failed';
        elsif not exists (
            select 1 from public.workflow_step_runs s
             where s.organization_id = p_organization_id
               and s.workflow_run_id = p_workflow_run_id and s.status <> 'completed'
        ) then
            v_run_status := 'completed';
        else
            v_run_status := 'running';
        end if;
    end if;

    update public.workflow_runs
       set status = v_run_status,
           error_code = case when v_run_status in (
               'failed', 'unknown_outcome', 'quarantined'
           ) then p_error_code else null end,
           finished_at = case when v_run_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id,
        case when p_status = 'completed' then 'workflow.step.completed'
             when p_status = 'failed' then 'workflow.step.failed'
             else 'workflow.step.' || p_status end,
        'workflow_step', p_workflow_run_id::text,
        case when p_status in ('failed', 'unknown_outcome', 'quarantined')
             then 'failure' else 'success' end,
        jsonb_build_object(
            'run_id', p_workflow_run_id::text, 'node_id', p_node_id,
            'status', p_status, 'error_code', p_error_code
        )
    );

    if v_run_status in ('completed', 'failed', 'unknown_outcome', 'quarantined') then
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
        ) values (
            p_organization_id, v_run.actor_user_id,
            case when v_run_status = 'completed' then 'workflow.run.completed'
                 when v_run_status = 'failed' then 'workflow.run.failed'
                 when v_run_status = 'quarantined' then 'workflow.run.quarantined'
                 else 'workflow.run.unknown_outcome' end,
            'workflow_run', p_workflow_run_id::text,
            case when v_run_status = 'completed' then 'success' else 'failure' end,
            jsonb_build_object('run_id', p_workflow_run_id::text, 'status', v_run_status)
        );
    end if;
    return v_run_status;
end;
$function$;

create or replace function public.cancel_workflow_run(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_actor_user_id uuid
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
begin
    if p_actor_user_id is null or not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'WORKFLOW_CANCEL_FORBIDDEN' using errcode = '42501';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found then
        raise exception 'WORKFLOW_RUN_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_run.status in ('completed', 'failed', 'cancelled', 'unknown_outcome', 'quarantined') then
        return false;
    end if;
    if exists (
        select 1 from public.workflow_step_runs s
         where s.organization_id = p_organization_id
           and s.workflow_run_id = p_workflow_run_id and s.status = 'running'
    ) then
        raise exception 'WORKFLOW_CANCEL_REQUIRES_COOPERATIVE_STOP' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and status in ('pending', 'waiting');
    update public.workflow_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.cancelled',
        'workflow_run', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'status', 'cancelled')
    );
    return true;
end;
$function$;

revoke all on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    from public, anon, authenticated, service_role;
revoke all on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    from public, anon, authenticated, service_role;
revoke all on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.cancel_workflow_run(uuid, uuid, uuid)
    from public, anon, authenticated, service_role;

grant execute on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    to service_role;
grant execute on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    to service_role;
grant execute on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    to service_role;
grant execute on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    to service_role;
grant execute on function public.cancel_workflow_run(uuid, uuid, uuid)
    to service_role;

commit;
),
    error_code text check (error_code is null or error_code ~ '^[A-Z0-9_]{1,96}$'),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    started_at timestamptz,
    finished_at timestamptz,
    unique (workflow_run_id, node_id),
    foreign key (organization_id, workflow_run_id)
        references public.workflow_runs (organization_id, id) on delete cascade,
    check (
        (status = 'running' and lease_token is not null and lease_expires_at is not null)
        or (status <> 'running' and lease_token is null and lease_expires_at is null)
    )
);

create index workflow_runs_org_status_created_idx
    on public.workflow_runs (organization_id, status, created_at);
create index workflow_step_runs_claim_idx
    on public.workflow_step_runs (status, created_at);
create index workflow_step_runs_org_run_status_idx
    on public.workflow_step_runs (organization_id, workflow_run_id, status);

alter table public.workflow_definition_versions enable row level security;
alter table public.workflow_definition_versions force row level security;
alter table public.workflow_runs enable row level security;
alter table public.workflow_runs force row level security;
alter table public.workflow_step_runs enable row level security;
alter table public.workflow_step_runs force row level security;

create policy workflow_definition_versions_select_member
    on public.workflow_definition_versions for select to authenticated
    using (private.is_org_member(organization_id));
create policy workflow_runs_select_member
    on public.workflow_runs for select to authenticated
    using (private.is_org_member(organization_id));
create policy workflow_step_runs_select_member
    on public.workflow_step_runs for select to authenticated
    using (private.is_org_member(organization_id));

revoke all on public.workflow_definition_versions, public.workflow_runs,
    public.workflow_step_runs from public, anon, authenticated, service_role;
grant select on public.workflow_definition_versions, public.workflow_runs,
    public.workflow_step_runs to authenticated, service_role;

create or replace function public.create_workflow_definition_version(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_version integer,
    p_definition jsonb,
    p_definition_digest text,
    p_actor_user_id uuid
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_workflow_key text;
    v_existing_id uuid;
    v_existing_digest text;
    v_existing_definition jsonb;
    v_id uuid;
begin
    if p_organization_id is null or p_workflow_registry_id is null
       or p_actor_user_id is null or p_version is null or p_version < 1
       or p_definition is null or jsonb_typeof(p_definition) <> 'object'
       or octet_length(p_definition::text) > 65536
       or p_definition ->> 'version' is distinct from p_version::text
       or p_definition ->> 'schema_version' is distinct from '1'
       or p_definition_digest is null
       or p_definition_digest !~ '^[0-9a-f]{64}$' then
        raise exception 'WORKFLOW_DEFINITION_INVALID' using errcode = '22023';
    end if;
    if jsonb_typeof(p_definition -> 'nodes') is distinct from 'array' then
        raise exception 'WORKFLOW_DEFINITION_NODES_INVALID' using errcode = '22023';
    end if;
    if jsonb_array_length(p_definition -> 'nodes') not between 2 and 50 then
        raise exception 'WORKFLOW_DEFINITION_NODE_COUNT_INVALID' using errcode = '22023';
    end if;

    select workflow_key into v_workflow_key
      from public.workflow_registry
     where organization_id = p_organization_id and id = p_workflow_registry_id
     for share;
    if not found then
        raise exception 'WORKFLOW_NOT_FOUND' using errcode = 'P0002';
    end if;
    if p_definition ->> 'workflow_key' is distinct from v_workflow_key then
        raise exception 'WORKFLOW_DEFINITION_KEY_MISMATCH' using errcode = '22023';
    end if;
    if not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin')
    ) then
        raise exception 'WORKFLOW_DEFINITION_FORBIDDEN' using errcode = '42501';
    end if;

    select id, definition_digest, definition
      into v_existing_id, v_existing_digest, v_existing_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id
       and workflow_registry_id = p_workflow_registry_id and version = p_version
     for update;
    if found then
        if v_existing_digest is distinct from p_definition_digest
           or v_existing_definition is distinct from p_definition then
            raise exception 'WORKFLOW_VERSION_IMMUTABLE' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.workflow_definition_versions (
        organization_id, workflow_registry_id, version,
        definition, definition_digest, created_by
    ) values (
        p_organization_id, p_workflow_registry_id, p_version,
        p_definition, p_definition_digest, p_actor_user_id
    )
    on conflict (organization_id, workflow_registry_id, version) do nothing
    returning id into v_id;

    if v_id is null then
        select id, definition_digest, definition
          into v_existing_id, v_existing_digest, v_existing_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id
           and workflow_registry_id = p_workflow_registry_id and version = p_version
         for update;
        if v_existing_digest is distinct from p_definition_digest
           or v_existing_definition is distinct from p_definition then
            raise exception 'WORKFLOW_VERSION_IMMUTABLE' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.definition.created',
        'workflow', v_workflow_key, 'success',
        jsonb_build_object('workflow_key', v_workflow_key, 'definition_version', p_version)
    );
    return v_id;
end;
$function$;

create or replace function public.create_workflow_run(
    p_organization_id uuid,
    p_workflow_registry_id uuid,
    p_definition_version_id uuid,
    p_trigger_kind text,
    p_trigger_ref text,
    p_actor_user_id uuid,
    p_idempotency_key_hash text,
    p_trigger_fingerprint text
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_workflow_key text;
    v_enabled boolean;
    v_roles text[];
    v_definition jsonb;
    v_existing_id uuid;
    v_existing_registry_id uuid;
    v_existing_definition_id uuid;
    v_existing_fingerprint text;
    v_run_id uuid;
    v_node jsonb;
begin
    if p_organization_id is null or p_workflow_registry_id is null
       or p_definition_version_id is null
       or p_trigger_kind is null or p_trigger_kind not in ('manual', 'event')
       or p_idempotency_key_hash is null
       or p_idempotency_key_hash !~ '^[0-9a-f]{64}$'
       or p_trigger_fingerprint is null
       or p_trigger_fingerprint !~ '^[0-9a-f]{64}$'
       or (p_trigger_ref is not null
           and p_trigger_ref !~ '^[A-Za-z0-9._:/@+-]{1,160}$') then
        raise exception 'WORKFLOW_RUN_INPUT_INVALID' using errcode = '22023';
    end if;

    select workflow_key, is_enabled, required_roles
      into v_workflow_key, v_enabled, v_roles
      from public.workflow_registry
     where organization_id = p_organization_id and id = p_workflow_registry_id
     for share;
    if not found or not v_enabled then
        raise exception 'WORKFLOW_NOT_ENABLED' using errcode = '42501';
    end if;

    select definition into v_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id
       and workflow_registry_id = p_workflow_registry_id
       and id = p_definition_version_id;
    if not found then
        raise exception 'WORKFLOW_DEFINITION_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_definition ->> 'trigger' is distinct from p_trigger_kind then
        raise exception 'WORKFLOW_TRIGGER_KIND_MISMATCH' using errcode = '22023';
    end if;

    if p_actor_user_id is not null and not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id and m.status = 'active'
           and (p_trigger_kind <> 'manual' or m.role = any(v_roles))
    ) then
        raise exception 'WORKFLOW_RUN_FORBIDDEN' using errcode = '42501';
    end if;
    if p_trigger_kind = 'manual' and p_actor_user_id is null then
        raise exception 'WORKFLOW_ACTOR_REQUIRED' using errcode = '42501';
    end if;

    select id, workflow_registry_id, definition_version_id, trigger_fingerprint
      into v_existing_id, v_existing_registry_id, v_existing_definition_id, v_existing_fingerprint
      from public.workflow_runs
     where organization_id = p_organization_id
       and idempotency_key_hash = p_idempotency_key_hash;
    if found then
        if v_existing_registry_id is distinct from p_workflow_registry_id
           or v_existing_definition_id is distinct from p_definition_version_id
           or v_existing_fingerprint is distinct from p_trigger_fingerprint then
            raise exception 'WORKFLOW_IDEMPOTENCY_CONFLICT' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    insert into public.workflow_runs (
        organization_id, workflow_registry_id, definition_version_id,
        trigger_kind, trigger_ref, actor_user_id, idempotency_key_hash, trigger_fingerprint
    ) values (
        p_organization_id, p_workflow_registry_id, p_definition_version_id,
        p_trigger_kind, p_trigger_ref, p_actor_user_id, p_idempotency_key_hash,
        p_trigger_fingerprint
    )
    on conflict (organization_id, idempotency_key_hash) do nothing
    returning id into v_run_id;

    if v_run_id is null then
        select id, workflow_registry_id, definition_version_id, trigger_fingerprint
          into v_existing_id, v_existing_registry_id, v_existing_definition_id, v_existing_fingerprint
          from public.workflow_runs
         where organization_id = p_organization_id
           and idempotency_key_hash = p_idempotency_key_hash;
        if v_existing_registry_id is distinct from p_workflow_registry_id
           or v_existing_definition_id is distinct from p_definition_version_id
           or v_existing_fingerprint is distinct from p_trigger_fingerprint then
            raise exception 'WORKFLOW_IDEMPOTENCY_CONFLICT' using errcode = '23505';
        end if;
        return v_existing_id;
    end if;

    for v_node in select value from jsonb_array_elements(v_definition -> 'nodes')
    loop
        if v_node ->> 'node_id' is null
           or coalesce(v_node ->> 'kind', '') not in (
               'condition', 'transform', 'agent.run', 'tool.execute', 'wait', 'terminal'
           )
           or jsonb_typeof(coalesce(v_node -> 'depends_on', '[]'::jsonb)) <> 'array' then
            raise exception 'WORKFLOW_DEFINITION_NODE_INVALID' using errcode = '22023';
        end if;
        insert into public.workflow_step_runs (
            organization_id, workflow_run_id, node_id, node_kind, depends_on
        ) values (
            p_organization_id, v_run_id, v_node ->> 'node_id',
            v_node ->> 'kind', coalesce(v_node -> 'depends_on', '[]'::jsonb)
        );
    end loop;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.admitted',
        'workflow_run', v_run_id::text, 'success',
        jsonb_build_object('workflow_key', v_workflow_key, 'status', 'queued')
    );
    return v_run_id;
end;
$function$;

create or replace function public.claim_workflow_step(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_seconds integer default 60
)
returns table (lease_generation bigint, attempt integer, lease_expires_at timestamptz)
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
    v_step public.workflow_step_runs%rowtype;
    v_definition jsonb;
    v_node jsonb;
begin
    if p_organization_id is null or p_workflow_run_id is null
       or p_node_id is null or p_lease_token is null
       or p_lease_seconds is null or p_lease_seconds not between 5 and 300 then
        raise exception 'WORKFLOW_CLAIM_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('queued', 'running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_CLAIMABLE' using errcode = '55000';
    end if;

    select definition into v_definition
      from public.workflow_definition_versions
     where organization_id = p_organization_id and id = v_run.definition_version_id;
    select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
     where value ->> 'node_id' = p_node_id;
    if not found then
        raise exception 'WORKFLOW_NODE_NOT_FOUND' using errcode = 'P0002';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found then
        raise exception 'WORKFLOW_STEP_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_step.status = 'running' then
        raise exception 'WORKFLOW_STEP_LEASE_REQUIRES_RECONCILIATION' using errcode = '55000';
    end if;
    if v_step.status <> 'pending' then
        raise exception 'WORKFLOW_STEP_NOT_READY' using errcode = '55000';
    end if;

    if exists (
        select 1
          from jsonb_array_elements(coalesce(v_node -> 'depends_on', '[]'::jsonb)) dependency
         where not exists (
            select 1 from public.workflow_step_runs dependency_run
             where dependency_run.organization_id = p_organization_id
               and dependency_run.workflow_run_id = p_workflow_run_id
               and dependency_run.node_id = dependency.value #>> '{}'
               and dependency_run.status = 'completed'
         )
    ) then
        raise exception 'WORKFLOW_STEP_DEPENDENCIES_NOT_READY' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'running', attempt = v_step.attempt + 1,
           lease_token = p_lease_token,
           lease_generation = v_step.lease_generation + 1,
           lease_expires_at = now() + make_interval(secs => p_lease_seconds),
           started_at = coalesce(started_at, now()), updated_at = now()
     where id = v_step.id
     returning * into v_step;

    update public.workflow_runs
       set status = 'running', started_at = coalesce(started_at, now()), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id, 'workflow.step.started',
        'workflow_step', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'node_id', p_node_id)
    );
    return query select v_step.lease_generation, v_step.attempt, v_step.lease_expires_at;
end;
$function$;

create or replace function public.complete_workflow_step(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_node_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_output_digest text default null,
    p_error_code text default null,
    p_output_ref text default null
)
returns text
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
    v_step public.workflow_step_runs%rowtype;
    v_definition jsonb;
    v_node jsonb;
    v_run_status text;
begin
    if p_status is null or p_status not in (
           'completed', 'failed', 'waiting', 'unknown_outcome', 'quarantined'
       )
       or p_organization_id is null or p_workflow_run_id is null or p_node_id is null
       or p_lease_token is null or p_lease_generation is null
       or (p_output_digest is not null and p_output_digest !~ '^[0-9a-f]{64}
           and (p_error_code is null or p_error_code !~ '^[A-Z0-9_]{1,96}$')) then
        raise exception 'WORKFLOW_COMPLETION_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_ACTIVE' using errcode = '55000';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found or v_step.status <> 'running'
       or v_step.lease_token <> p_lease_token
       or v_step.lease_generation <> p_lease_generation
       or v_step.lease_expires_at <= now() then
        raise exception 'WORKFLOW_STEP_LEASE_STALE' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = p_status, output_digest = p_output_digest,
           output_ref = p_output_ref, error_code = p_error_code,
           lease_token = null, lease_expires_at = null,
           finished_at = case when p_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = v_step.id;

    if p_status = 'failed' then
        v_run_status := 'failed';
    elsif p_status = 'unknown_outcome' then
        v_run_status := 'unknown_outcome';
    elsif p_status = 'quarantined' then
        v_run_status := 'quarantined';
    elsif p_status = 'waiting' then
        v_run_status := 'waiting';
    else
        select definition into v_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id and id = v_run.definition_version_id;
        select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
         where value ->> 'node_id' = p_node_id;
        if v_node ->> 'kind' = 'terminal'
           and v_node -> 'config' ->> 'outcome' = 'failure' then
            v_run_status := 'failed';
        elsif not exists (
            select 1 from public.workflow_step_runs s
             where s.organization_id = p_organization_id
               and s.workflow_run_id = p_workflow_run_id and s.status <> 'completed'
        ) then
            v_run_status := 'completed';
        else
            v_run_status := 'running';
        end if;
    end if;

    update public.workflow_runs
       set status = v_run_status,
           error_code = case when v_run_status in (
               'failed', 'unknown_outcome', 'quarantined'
           ) then p_error_code else null end,
           finished_at = case when v_run_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id,
        case when p_status = 'completed' then 'workflow.step.completed'
             when p_status = 'failed' then 'workflow.step.failed'
             else 'workflow.step.' || p_status end,
        'workflow_step', p_workflow_run_id::text,
        case when p_status in ('failed', 'unknown_outcome', 'quarantined')
             then 'failure' else 'success' end,
        jsonb_build_object(
            'run_id', p_workflow_run_id::text, 'node_id', p_node_id,
            'status', p_status, 'error_code', p_error_code
        )
    );

    if v_run_status in ('completed', 'failed', 'unknown_outcome', 'quarantined') then
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
        ) values (
            p_organization_id, v_run.actor_user_id,
            case when v_run_status = 'completed' then 'workflow.run.completed'
                 when v_run_status = 'failed' then 'workflow.run.failed'
                 when v_run_status = 'quarantined' then 'workflow.run.quarantined'
                 else 'workflow.run.unknown_outcome' end,
            'workflow_run', p_workflow_run_id::text,
            case when v_run_status = 'completed' then 'success' else 'failure' end,
            jsonb_build_object('run_id', p_workflow_run_id::text, 'status', v_run_status)
        );
    end if;
    return v_run_status;
end;
$function$;

create or replace function public.cancel_workflow_run(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_actor_user_id uuid
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
begin
    if p_actor_user_id is null or not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'WORKFLOW_CANCEL_FORBIDDEN' using errcode = '42501';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found then
        raise exception 'WORKFLOW_RUN_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_run.status in ('completed', 'failed', 'cancelled', 'unknown_outcome', 'quarantined') then
        return false;
    end if;
    if exists (
        select 1 from public.workflow_step_runs s
         where s.organization_id = p_organization_id
           and s.workflow_run_id = p_workflow_run_id and s.status = 'running'
    ) then
        raise exception 'WORKFLOW_CANCEL_REQUIRES_COOPERATIVE_STOP' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and status in ('pending', 'waiting');
    update public.workflow_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.cancelled',
        'workflow_run', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'status', 'cancelled')
    );
    return true;
end;
$function$;

revoke all on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    from public, anon, authenticated, service_role;
revoke all on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    from public, anon, authenticated, service_role;
revoke all on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.cancel_workflow_run(uuid, uuid, uuid)
    from public, anon, authenticated, service_role;

grant execute on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    to service_role;
grant execute on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    to service_role;
grant execute on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    to service_role;
grant execute on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    to service_role;
grant execute on function public.cancel_workflow_run(uuid, uuid, uuid)
    to service_role;

commit;
)
       or (p_output_ref is not null and p_output_ref !~ '^[A-Za-z0-9._:/-]{1,512}
           and (p_error_code is null or p_error_code !~ '^[A-Z0-9_]{1,96}$')) then
        raise exception 'WORKFLOW_COMPLETION_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_ACTIVE' using errcode = '55000';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found or v_step.status <> 'running'
       or v_step.lease_token <> p_lease_token
       or v_step.lease_generation <> p_lease_generation
       or v_step.lease_expires_at <= now() then
        raise exception 'WORKFLOW_STEP_LEASE_STALE' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = p_status, output_digest = p_output_digest,
           output_ref = p_output_ref, error_code = p_error_code,
           lease_token = null, lease_expires_at = null,
           finished_at = case when p_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = v_step.id;

    if p_status = 'failed' then
        v_run_status := 'failed';
    elsif p_status = 'unknown_outcome' then
        v_run_status := 'unknown_outcome';
    elsif p_status = 'quarantined' then
        v_run_status := 'quarantined';
    elsif p_status = 'waiting' then
        v_run_status := 'waiting';
    else
        select definition into v_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id and id = v_run.definition_version_id;
        select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
         where value ->> 'node_id' = p_node_id;
        if v_node ->> 'kind' = 'terminal'
           and v_node -> 'config' ->> 'outcome' = 'failure' then
            v_run_status := 'failed';
        elsif not exists (
            select 1 from public.workflow_step_runs s
             where s.organization_id = p_organization_id
               and s.workflow_run_id = p_workflow_run_id and s.status <> 'completed'
        ) then
            v_run_status := 'completed';
        else
            v_run_status := 'running';
        end if;
    end if;

    update public.workflow_runs
       set status = v_run_status,
           error_code = case when v_run_status in (
               'failed', 'unknown_outcome', 'quarantined'
           ) then p_error_code else null end,
           finished_at = case when v_run_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id,
        case when p_status = 'completed' then 'workflow.step.completed'
             when p_status = 'failed' then 'workflow.step.failed'
             else 'workflow.step.' || p_status end,
        'workflow_step', p_workflow_run_id::text,
        case when p_status in ('failed', 'unknown_outcome', 'quarantined')
             then 'failure' else 'success' end,
        jsonb_build_object(
            'run_id', p_workflow_run_id::text, 'node_id', p_node_id,
            'status', p_status, 'error_code', p_error_code
        )
    );

    if v_run_status in ('completed', 'failed', 'unknown_outcome', 'quarantined') then
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
        ) values (
            p_organization_id, v_run.actor_user_id,
            case when v_run_status = 'completed' then 'workflow.run.completed'
                 when v_run_status = 'failed' then 'workflow.run.failed'
                 when v_run_status = 'quarantined' then 'workflow.run.quarantined'
                 else 'workflow.run.unknown_outcome' end,
            'workflow_run', p_workflow_run_id::text,
            case when v_run_status = 'completed' then 'success' else 'failure' end,
            jsonb_build_object('run_id', p_workflow_run_id::text, 'status', v_run_status)
        );
    end if;
    return v_run_status;
end;
$function$;

create or replace function public.cancel_workflow_run(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_actor_user_id uuid
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
begin
    if p_actor_user_id is null or not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'WORKFLOW_CANCEL_FORBIDDEN' using errcode = '42501';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found then
        raise exception 'WORKFLOW_RUN_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_run.status in ('completed', 'failed', 'cancelled', 'unknown_outcome', 'quarantined') then
        return false;
    end if;
    if exists (
        select 1 from public.workflow_step_runs s
         where s.organization_id = p_organization_id
           and s.workflow_run_id = p_workflow_run_id and s.status = 'running'
    ) then
        raise exception 'WORKFLOW_CANCEL_REQUIRES_COOPERATIVE_STOP' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and status in ('pending', 'waiting');
    update public.workflow_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.cancelled',
        'workflow_run', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'status', 'cancelled')
    );
    return true;
end;
$function$;

revoke all on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    from public, anon, authenticated, service_role;
revoke all on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    from public, anon, authenticated, service_role;
revoke all on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.cancel_workflow_run(uuid, uuid, uuid)
    from public, anon, authenticated, service_role;

grant execute on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    to service_role;
grant execute on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    to service_role;
grant execute on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    to service_role;
grant execute on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    to service_role;
grant execute on function public.cancel_workflow_run(uuid, uuid, uuid)
    to service_role;

commit;
)
       or (p_status in ('failed', 'unknown_outcome', 'quarantined')
           and (p_error_code is null or p_error_code !~ '^[A-Z0-9_]{1,96}$')) then
        raise exception 'WORKFLOW_COMPLETION_INPUT_INVALID' using errcode = '22023';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found or v_run.status not in ('running', 'waiting') then
        raise exception 'WORKFLOW_RUN_NOT_ACTIVE' using errcode = '55000';
    end if;

    select * into v_step from public.workflow_step_runs
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and node_id = p_node_id
     for update;
    if not found or v_step.status <> 'running'
       or v_step.lease_token <> p_lease_token
       or v_step.lease_generation <> p_lease_generation
       or v_step.lease_expires_at <= now() then
        raise exception 'WORKFLOW_STEP_LEASE_STALE' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = p_status, output_digest = p_output_digest,
           output_ref = p_output_ref, error_code = p_error_code,
           lease_token = null, lease_expires_at = null,
           finished_at = case when p_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = v_step.id;

    if p_status = 'failed' then
        v_run_status := 'failed';
    elsif p_status = 'unknown_outcome' then
        v_run_status := 'unknown_outcome';
    elsif p_status = 'quarantined' then
        v_run_status := 'quarantined';
    elsif p_status = 'waiting' then
        v_run_status := 'waiting';
    else
        select definition into v_definition
          from public.workflow_definition_versions
         where organization_id = p_organization_id and id = v_run.definition_version_id;
        select value into v_node from jsonb_array_elements(v_definition -> 'nodes')
         where value ->> 'node_id' = p_node_id;
        if v_node ->> 'kind' = 'terminal'
           and v_node -> 'config' ->> 'outcome' = 'failure' then
            v_run_status := 'failed';
        elsif not exists (
            select 1 from public.workflow_step_runs s
             where s.organization_id = p_organization_id
               and s.workflow_run_id = p_workflow_run_id and s.status <> 'completed'
        ) then
            v_run_status := 'completed';
        else
            v_run_status := 'running';
        end if;
    end if;

    update public.workflow_runs
       set status = v_run_status,
           error_code = case when v_run_status in (
               'failed', 'unknown_outcome', 'quarantined'
           ) then p_error_code else null end,
           finished_at = case when v_run_status in (
               'completed', 'failed', 'unknown_outcome', 'quarantined'
           ) then now() else null end,
           updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, v_run.actor_user_id,
        case when p_status = 'completed' then 'workflow.step.completed'
             when p_status = 'failed' then 'workflow.step.failed'
             else 'workflow.step.' || p_status end,
        'workflow_step', p_workflow_run_id::text,
        case when p_status in ('failed', 'unknown_outcome', 'quarantined')
             then 'failure' else 'success' end,
        jsonb_build_object(
            'run_id', p_workflow_run_id::text, 'node_id', p_node_id,
            'status', p_status, 'error_code', p_error_code
        )
    );

    if v_run_status in ('completed', 'failed', 'unknown_outcome', 'quarantined') then
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
        ) values (
            p_organization_id, v_run.actor_user_id,
            case when v_run_status = 'completed' then 'workflow.run.completed'
                 when v_run_status = 'failed' then 'workflow.run.failed'
                 when v_run_status = 'quarantined' then 'workflow.run.quarantined'
                 else 'workflow.run.unknown_outcome' end,
            'workflow_run', p_workflow_run_id::text,
            case when v_run_status = 'completed' then 'success' else 'failure' end,
            jsonb_build_object('run_id', p_workflow_run_id::text, 'status', v_run_status)
        );
    end if;
    return v_run_status;
end;
$function$;

create or replace function public.cancel_workflow_run(
    p_organization_id uuid,
    p_workflow_run_id uuid,
    p_actor_user_id uuid
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $function$
declare
    v_run public.workflow_runs%rowtype;
begin
    if p_actor_user_id is null or not exists (
        select 1 from public.organization_members m
         where m.organization_id = p_organization_id and m.user_id = p_actor_user_id
           and m.status = 'active' and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'WORKFLOW_CANCEL_FORBIDDEN' using errcode = '42501';
    end if;

    select * into v_run from public.workflow_runs
     where organization_id = p_organization_id and id = p_workflow_run_id
     for update;
    if not found then
        raise exception 'WORKFLOW_RUN_NOT_FOUND' using errcode = 'P0002';
    end if;
    if v_run.status in ('completed', 'failed', 'cancelled', 'unknown_outcome', 'quarantined') then
        return false;
    end if;
    if exists (
        select 1 from public.workflow_step_runs s
         where s.organization_id = p_organization_id
           and s.workflow_run_id = p_workflow_run_id and s.status = 'running'
    ) then
        raise exception 'WORKFLOW_CANCEL_REQUIRES_COOPERATIVE_STOP' using errcode = '55000';
    end if;

    update public.workflow_step_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where organization_id = p_organization_id
       and workflow_run_id = p_workflow_run_id and status in ('pending', 'waiting');
    update public.workflow_runs
       set status = 'cancelled', finished_at = now(), updated_at = now()
     where id = p_workflow_run_id;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_actor_user_id, 'workflow.run.cancelled',
        'workflow_run', p_workflow_run_id::text, 'success',
        jsonb_build_object('run_id', p_workflow_run_id::text, 'status', 'cancelled')
    );
    return true;
end;
$function$;

revoke all on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    from public, anon, authenticated, service_role;
revoke all on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    from public, anon, authenticated, service_role;
revoke all on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    from public, anon, authenticated, service_role;
revoke all on function public.cancel_workflow_run(uuid, uuid, uuid)
    from public, anon, authenticated, service_role;

grant execute on function public.create_workflow_definition_version(uuid, uuid, integer, jsonb, text, uuid)
    to service_role;
grant execute on function public.create_workflow_run(uuid, uuid, uuid, text, text, uuid, text, text)
    to service_role;
grant execute on function public.claim_workflow_step(uuid, uuid, text, uuid, integer)
    to service_role;
grant execute on function public.complete_workflow_step(uuid, uuid, text, uuid, bigint, text, text, text, text)
    to service_role;
grant execute on function public.cancel_workflow_run(uuid, uuid, uuid)
    to service_role;

commit;
