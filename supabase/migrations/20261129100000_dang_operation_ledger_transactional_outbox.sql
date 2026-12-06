-- DANG durable operation ledger + transactional outbox.
-- Source-only migration. Do not apply to canonical Supabase without explicit approval.
-- The accept RPC commits the operation and its outbox event in one PostgreSQL transaction.
begin;

create table public.agent_operations (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations(id) on delete cascade,
    actor_user_id uuid not null references auth.users(id) on delete restrict,
    operation_type text not null check (length(btrim(operation_type)) between 1 and 128),
    idempotency_key text not null check (length(idempotency_key) between 16 and 200),
    request_fingerprint_version smallint not null check (request_fingerprint_version between 1 and 10),
    request_fingerprint text not null check (request_fingerprint ~ '^[a-f0-9]{64}$'),
    request_id text not null check (length(btrim(request_id)) between 1 and 128),
    status text not null default 'accepted'
        check (status in (
            'accepted', 'running', 'succeeded', 'retryable_failure',
            'final_failure', 'cancelled', 'unknown_outcome'
        )),
    payload jsonb not null check (
        jsonb_typeof(payload) = 'object' and octet_length(payload::text) <= 65536
    ),
    result jsonb,
    error_code text,
    attempt_count integer not null default 0 check (attempt_count >= 0),
    max_attempts integer not null default 5 check (max_attempts between 1 and 20),
    next_attempt_at timestamptz not null default clock_timestamp(),
    lease_token uuid,
    lease_generation bigint not null default 0 check (lease_generation >= 0),
    lease_worker_id text,
    lease_expires_at timestamptz,
    created_at timestamptz not null default clock_timestamp(),
    updated_at timestamptz not null default clock_timestamp(),
    completed_at timestamptz,
    constraint agent_operations_idempotency_scope
        unique (organization_id, actor_user_id, operation_type, idempotency_key),
    constraint agent_operations_lease_consistency
        check ((lease_token is null) = (lease_expires_at is null)
            and (lease_token is null) = (lease_worker_id is null)),
    constraint agent_operations_terminal_consistency
        check (
            (status in ('succeeded', 'final_failure', 'cancelled', 'unknown_outcome')
                and completed_at is not null)
            or (status not in ('succeeded', 'final_failure', 'cancelled', 'unknown_outcome')
                and completed_at is null)
        )
);

create index agent_operations_due_idx
    on public.agent_operations (status, next_attempt_at, created_at)
    where status in ('accepted', 'retryable_failure');
create index agent_operations_org_actor_idx
    on public.agent_operations (organization_id, actor_user_id, created_at desc);

create table public.agent_outbox (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations(id) on delete cascade,
    operation_id uuid not null references public.agent_operations(id) on delete cascade,
    event_type text not null check (length(btrim(event_type)) between 1 and 128),
    payload jsonb not null check (jsonb_typeof(payload) = 'object'),
    status text not null default 'pending'
        check (status in ('pending', 'processing', 'delivered', 'dead_letter')),
    attempt_count integer not null default 0 check (attempt_count >= 0),
    max_attempts integer not null default 24 check (max_attempts between 1 and 100),
    available_at timestamptz not null default clock_timestamp(),
    lease_token uuid,
    lease_worker_id text,
    lease_expires_at timestamptz,
    delivered_at timestamptz,
    last_error_code text,
    created_at timestamptz not null default clock_timestamp(),
    updated_at timestamptz not null default clock_timestamp(),
    constraint agent_outbox_operation_event_unique unique (operation_id, event_type),
    constraint agent_outbox_lease_consistency
        check ((lease_token is null) = (lease_expires_at is null)
            and (lease_token is null) = (lease_worker_id is null)),
    constraint agent_outbox_delivery_consistency
        check ((status = 'delivered') = (delivered_at is not null))
);

create index agent_outbox_dispatch_idx
    on public.agent_outbox (available_at, created_at)
    where status in ('pending', 'processing');

alter table public.agent_operations enable row level security;
alter table public.agent_outbox enable row level security;
revoke all on public.agent_operations from public, anon, authenticated, service_role;
revoke all on public.agent_outbox from public, anon, authenticated, service_role;

create or replace function public.accept_agent_operation(
    p_organization_id uuid,
    p_actor_user_id uuid,
    p_operation_type text,
    p_idempotency_key text,
    p_request_fingerprint_version smallint,
    p_request_fingerprint text,
    p_request_id text,
    p_payload jsonb,
    p_max_attempts integer default 5
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
    v_operation_type text := btrim(coalesce(p_operation_type, ''));
    v_idempotency_key text := btrim(coalesce(p_idempotency_key, ''));
begin
    if p_organization_id is null or p_actor_user_id is null
       or length(v_operation_type) not between 1 and 128
       or length(v_idempotency_key) not between 16 and 200
       or p_request_fingerprint_version is null
       or p_request_fingerprint_version not between 1 and 10
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^[a-f0-9]{64}

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;
 then
        raise exception 'Invalid agent operation acceptance request'
            using errcode = '22023';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;
 then
        raise exception 'Invalid agent operation acceptance request'
            using errcode = '22023';
    end if;

    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;
 then
        raise exception 'Invalid agent operation acceptance request'
            using errcode = '22023';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;
 then
        raise exception 'Invalid agent operation acceptance request'
            using errcode = '22023';
    end if;

    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;
 then
        raise exception 'Invalid agent operation acceptance request'
            using errcode = '22023';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;
 then
        raise exception 'Invalid agent operation acceptance request'
            using errcode = '22023';
    end if;

    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;
 then
        raise exception 'Invalid agent operation acceptance request'
            using errcode = '22023';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;

       or p_request_id is null
       or length(btrim(p_request_id)) not between 1 and 128
       or p_payload is null
       or jsonb_typeof(p_payload) is distinct from 'object'
       or octet_length(p_payload::text) > 65536
       or p_max_attempts is null
       or p_max_attempts not between 1 and 20 then
        raise exception 'Invalid operation acceptance request';
    end if;
    -- The API must pass the actor from its verified Supabase identity context.
    -- This RPC is service_role-only; no browser role can impersonate an actor here.

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_operations (
        organization_id, actor_user_id, operation_type, idempotency_key,
        request_fingerprint_version, request_fingerprint, request_id,
        payload, max_attempts
    ) values (
        p_organization_id, p_actor_user_id, v_operation_type, v_idempotency_key,
        p_request_fingerprint_version, p_request_fingerprint, p_request_id,
        p_payload, p_max_attempts
    )
    on conflict (organization_id, actor_user_id, operation_type, idempotency_key)
    do nothing
    returning * into v_operation;

    if found then
        insert into public.agent_outbox (
            organization_id, operation_id, event_type, payload
        ) values (
            p_organization_id,
            v_operation.id,
            'agent.operation.accepted',
            jsonb_build_object(
                'operation_id', v_operation.id,
                'organization_id', p_organization_id,
                'actor_user_id', p_actor_user_id,
                'operation_type', v_operation_type
            )
        );
        return jsonb_build_object(
            'outcome', 'accepted',
            'operation_id', v_operation.id,
            'status', v_operation.status,
            'created', true
        );
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and actor_user_id = p_actor_user_id
       and operation_type = v_operation_type
       and idempotency_key = v_idempotency_key
     for update;

    if v_operation.request_fingerprint_version <> p_request_fingerprint_version
       or v_operation.request_fingerprint <> p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'operation_id', v_operation.id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created', false
    );
end;
$$;

create or replace function public.claim_agent_outbox(
    p_worker_id text,
    p_limit integer default 25,
    p_lease_seconds integer default 60
) returns setof public.agent_outbox
language plpgsql
security definer
set search_path = ''
as $$
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_limit is null or p_limit not between 1 and 100
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid outbox claim request';
    end if;

    update public.agent_outbox
       set status = 'dead_letter',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = 'MAX_DELIVERY_ATTEMPTS_EXHAUSTED',
           updated_at = clock_timestamp()
     where status in ('pending', 'processing')
       and attempt_count >= max_attempts
       and available_at <= clock_timestamp()
       and (status = 'pending' or lease_expires_at <= clock_timestamp());

    return query
    with candidates as (
        select o.id
          from public.agent_outbox o
         where (
             o.status = 'pending'
             or (o.status = 'processing' and o.lease_expires_at <= clock_timestamp())
         )
           and o.available_at <= clock_timestamp()
           and o.attempt_count < o.max_attempts
         order by o.available_at, o.created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_outbox o
       set status = 'processing',
           attempt_count = o.attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
      from candidates c
     where o.id = c.id
    returning o.*;
end;
$$;

create or replace function public.complete_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_outbox
       set status = 'delivered',
           delivered_at = clock_timestamp(),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp();
    return found;
end;
$$;

create or replace function public.fail_agent_outbox(
    p_outbox_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retry_delay_seconds integer default 30,
    p_max_attempts integer default 24
) returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
begin
    if p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400
       or p_max_attempts is null or p_max_attempts not between 1 and 100 then
        raise exception 'Invalid outbox retry policy';
    end if;

    update public.agent_outbox
       set status = case when attempt_count >= least(max_attempts, p_max_attempts)
                         then 'dead_letter' else 'pending' end,
           available_at = clock_timestamp() + make_interval(secs => p_retry_delay_seconds),
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           last_error_code = left(coalesce(p_error_code, 'DELIVERY_FAILED'), 128),
           updated_at = clock_timestamp()
     where id = p_outbox_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > clock_timestamp()
    returning status into v_status;

    return v_status;
end;
$$;

create or replace function public.claim_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation public.agent_operations%rowtype;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation claim request';
    end if;

    select * into v_operation
      from public.agent_operations
     where organization_id = p_organization_id
       and id = p_operation_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_operation.status = 'running'
       and (
           v_operation.lease_expires_at is null
           or v_operation.lease_expires_at <= clock_timestamp()
       ) then
        -- A crashed worker may already have caused an external side effect.
        -- Never auto-retry an ambiguous in-flight operation.
        update public.agent_operations
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where organization_id = p_organization_id
           and id = p_operation_id;
        return jsonb_build_object('outcome', 'unknown_outcome');
    end if;

    if v_operation.status not in ('accepted', 'retryable_failure')
       or v_operation.next_attempt_at > clock_timestamp() then
        return jsonb_build_object(
            'outcome', 'not_claimable',
            'status', v_operation.status,
            'next_attempt_at', v_operation.next_attempt_at,
            'lease_expires_at', v_operation.lease_expires_at
        );
    end if;

    if v_operation.attempt_count >= v_operation.max_attempts then
        update public.agent_operations
           set status = 'final_failure',
               error_code = 'MAX_ATTEMPTS_EXHAUSTED',
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
         where id = v_operation.id;
        return jsonb_build_object('outcome', 'final_failure');
    end if;

    update public.agent_operations
       set status = 'running',
           attempt_count = attempt_count + 1,
           lease_token = gen_random_uuid(),
           lease_generation = lease_generation + 1,
           lease_worker_id = btrim(p_worker_id),
           lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where id = v_operation.id
    returning * into v_operation;

    return jsonb_build_object(
        'outcome', 'acquired',
        'operation_id', v_operation.id,
        'organization_id', v_operation.organization_id,
        'actor_user_id', v_operation.actor_user_id,
        'operation_type', v_operation.operation_type,
        'idempotency_key', v_operation.idempotency_key,
        'status', v_operation.status,
        'lease_token', v_operation.lease_token,
        'lease_generation', v_operation.lease_generation,
        'lease_worker_id', v_operation.lease_worker_id,
        'lease_expires_at', v_operation.lease_expires_at,
        'attempt_count', v_operation.attempt_count,
        'payload', v_operation.payload
    );
end;
$$;

create or replace function public.renew_agent_operation_lease(
    p_organization_id uuid,
    p_operation_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_lease_seconds is null or p_lease_seconds not between 15 and 300 then
        raise exception 'Invalid operation lease renewal request';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp()
    returning lease_expires_at into v_expires_at;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'lease_generation', p_lease_generation,
        'lease_expires_at', v_expires_at
    );
end;
$$;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_count integer;
begin
    if p_limit is null or p_limit not between 1 and 1000 then
        raise exception 'Invalid expired-operation reconciliation limit';
    end if;

    with expired as (
        select id
          from public.agent_operations
         where status = 'running'
           and (
               lease_expires_at is null
               or lease_expires_at <= clock_timestamp()
           )
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    )
    update public.agent_operations o
       set status = 'unknown_outcome',
           error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = clock_timestamp(),
           updated_at = clock_timestamp()
      from expired e
     where o.id = e.id;

    get diagnostics v_count = row_count;
    return v_count;
end;
$$;

-- Prevent sensitive credentials from entering durable operation results, even
-- when a service-side caller bypasses the Python worker's defensive filter.
create or replace function public._agent_jsonb_has_sensitive_result_key(
    p_value jsonb
) returns boolean
language plpgsql
immutable
set search_path = ''
as $agent_jsonb_sensitive$
declare
    v_key text;
    v_child jsonb;
    v_normalized_key text;
    v_sensitive_part text;
    v_sensitive_parts constant text[] := array[
        'password', 'secret', 'token', 'authorization',
        'cookie', 'credential', 'api_key', 'apikey'
    ];
begin
    if p_value is null then
        return false;
    end if;

    if jsonb_typeof(p_value) = 'object' then
        for v_key, v_child in
            select key, value from jsonb_each(p_value)
        loop
            v_normalized_key := replace(lower(v_key), '-', '_');
            foreach v_sensitive_part in array v_sensitive_parts loop
                if position(v_sensitive_part in v_normalized_key) > 0 then
                    return true;
                end if;
            end loop;
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    elsif jsonb_typeof(p_value) = 'array' then
        for v_child in select value from jsonb_array_elements(p_value)
        loop
            if public._agent_jsonb_has_sensitive_result_key(v_child) then
                return true;
            end if;
        end loop;
    end if;

    return false;
end;
$agent_jsonb_sensitive$;

revoke all on function public._agent_jsonb_has_sensitive_result_key(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.complete_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_lease_token uuid,
    p_lease_generation bigint,
    p_status text,
    p_result jsonb default null,
    p_error_code text default null,
    p_retry_delay_seconds integer default 30
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status is null or p_status not in (
        'succeeded', 'retryable_failure', 'final_failure', 'cancelled', 'unknown_outcome'
    ) or (p_result is not null and (
        jsonb_typeof(p_result) is distinct from 'object'
        or octet_length(p_result::text) > 65536
        or public._agent_jsonb_has_sensitive_result_key(p_result)
    ))
      or p_retry_delay_seconds is null or p_retry_delay_seconds not between 1 and 86400 then
        raise exception 'Invalid operation completion state';
    end if;

    update public.agent_operations
       set status = p_status,
           result = p_result,
           error_code = case when p_error_code is null then null
                             else left(p_error_code, 128) end,
           next_attempt_at = case when p_status = 'retryable_failure'
                                  then clock_timestamp() + make_interval(secs => p_retry_delay_seconds)
                                  else next_attempt_at end,
           lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null,
           completed_at = case when p_status in (
               'succeeded', 'final_failure', 'cancelled', 'unknown_outcome'
           ) then clock_timestamp() else null end,
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'running'
       and lease_token = p_lease_token
       and lease_generation = p_lease_generation
       and lease_expires_at > clock_timestamp();

    return found;
end;
$$;

create or replace function public.resolve_unknown_agent_operation(
    p_organization_id uuid,
    p_operation_id uuid,
    p_resolver_user_id uuid,
    p_resolution text,
    p_result jsonb default null,
    p_reason text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_operation_id uuid;
begin
    if p_resolution is null or p_resolution not in ('succeeded', 'final_failure', 'cancelled')
       or p_organization_id is null or p_operation_id is null or p_resolver_user_id is null
       or (p_result is not null and (
            jsonb_typeof(p_result) is distinct from 'object'
            or octet_length(p_result::text) > 65536
             or public._agent_jsonb_has_sensitive_result_key(p_result)
       ))
       or length(btrim(coalesce(p_reason, ''))) not between 1 and 1000 then
        raise exception 'Invalid unknown-outcome resolution';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_resolver_user_id
           and m.status = 'active'
           and m.role in ('owner', 'admin', 'manager')
    ) then
        raise exception 'Resolver must be an active organization manager'
            using errcode = '42501';
    end if;

    update public.agent_operations
       set status = p_resolution,
           result = p_result,
           error_code = case when p_resolution = 'succeeded' then null
                             else left(coalesce(p_reason, 'MANUALLY_RESOLVED'), 128) end,
           updated_at = clock_timestamp(),
           completed_at = clock_timestamp()
     where organization_id = p_organization_id
       and id = p_operation_id
       and status = 'unknown_outcome'
    returning id into v_operation_id;

    if not found then
        return false;
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id, outcome, details
    ) values (
        p_organization_id, p_resolver_user_id, 'agent.operation.outcome_resolved',
        'agent_operation', v_operation_id::text, 'success',
        jsonb_build_object('resolution', p_resolution, 'reason', p_reason)
    );
    return true;
end;
$$;

revoke all on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_outbox(text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_outbox(uuid, uuid)
    from public, anon, authenticated;
revoke all on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    from public, anon, authenticated;
revoke all on function public.claim_agent_operation(uuid, uuid, text, integer)
    from public, anon, authenticated;
revoke all on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    from public, anon, authenticated;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
revoke all on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    from public, anon, authenticated;

grant execute on function public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)
    to service_role;
grant execute on function public.claim_agent_outbox(text, integer, integer)
    to service_role;
grant execute on function public.complete_agent_outbox(uuid, uuid)
    to service_role;
grant execute on function public.fail_agent_outbox(uuid, uuid, text, integer, integer)
    to service_role;
grant execute on function public.claim_agent_operation(uuid, uuid, text, integer)
    to service_role;
grant execute on function public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)
    to service_role;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;
grant execute on function public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)
    to service_role;

commit;
