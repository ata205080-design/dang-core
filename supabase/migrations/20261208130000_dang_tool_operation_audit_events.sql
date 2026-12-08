-- Persist durable tool execution outcomes atomically with the lease-fenced operation transition.
-- This replaces only the existing completion RPC; acceptance, leases, retries and recovery remain unchanged.

begin;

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
declare
    v_actor_user_id uuid;
    v_payload jsonb;
    v_operation_type text;
    v_tool_name text;
    v_request_id text;
    v_trace_id text;
    v_details jsonb;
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
       and lease_expires_at > clock_timestamp()
    returning actor_user_id, payload, operation_type
         into v_actor_user_id, v_payload, v_operation_type;

    if not found then
        return false;
    end if;

    v_tool_name := v_payload #>> '{tool,tool_id}';
    if v_tool_name is null or v_tool_name !~ '^[A-Za-z0-9._:/@+-]{1,160}$' then
        v_tool_name := v_operation_type;
    end if;
    v_request_id := v_payload ->> 'request_id';
    if v_request_id !~ '^[A-Za-z0-9._:/@+-]{1,160}$' then
        v_request_id := null;
    end if;
    v_trace_id := v_payload ->> 'trace_id';
    if v_trace_id !~ '^[A-Za-z0-9._:/@+-]{1,160}$' then
        v_trace_id := null;
    end if;

    v_details := jsonb_build_object('tool_name', v_tool_name, 'status', p_status);
    if v_request_id is not null then
        v_details := v_details || jsonb_build_object('request_id', v_request_id);
    end if;
    if p_error_code is not null
       and left(p_error_code, 160) ~ '^[A-Za-z0-9._:/@+-]{1,160}$' then
        v_details := v_details || jsonb_build_object('error_code', left(p_error_code, 160));
    end if;

    if v_operation_type = 'tool.execute.v1' or (v_payload ? 'tool') then
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id,
            outcome, trace_id, details
        ) values (
            p_organization_id,
            v_actor_user_id,
            case when p_status = 'succeeded'
                 then 'tool.dispatch.completed' else 'tool.dispatch.failed' end,
            'tool',
            v_tool_name,
            case when p_status = 'succeeded' then 'success' else 'failure' end,
            v_trace_id,
            v_details
        );
    end if;

    return true;
end;
$$;

revoke all on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    from public, anon, authenticated;
grant execute on function public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)
    to service_role;

create or replace function public.reconcile_expired_agent_operations(
    p_limit integer default 100
) returns integer
language plpgsql
security definer
set search_path = ''
as $audit_reconcile$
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
           and (lease_expires_at is null or lease_expires_at <= clock_timestamp())
         order by lease_expires_at nulls first, created_at
         for update skip locked
         limit p_limit
    ),
    updated as (
        update public.agent_operations o
           set status = 'unknown_outcome',
               error_code = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN',
               lease_token = null,
               lease_worker_id = null,
               lease_expires_at = null,
               completed_at = clock_timestamp(),
               updated_at = clock_timestamp()
          from expired e
         where o.id = e.id
        returning o.organization_id, o.actor_user_id, o.id,
                  o.operation_type, o.payload, o.error_code
    ),
    audit_rows as (
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id,
            outcome, trace_id, details
        )
        select
            u.organization_id,
            u.actor_user_id,
            'tool.dispatch.failed',
            'tool',
            coalesce(
                case when length(u.payload #>> '{tool,tool_id}') between 1 and 160
                          and (u.payload #>> '{tool,tool_id}') !~ '[^A-Za-z0-9._:/@+-]'
                    then u.payload #>> '{tool,tool_id}' end,
                u.operation_type
            ),
            'failure',
            case when length(u.payload ->> 'trace_id') between 1 and 160
                      and (u.payload ->> 'trace_id') !~ '[^A-Za-z0-9._:/@+-]'
                then u.payload ->> 'trace_id' end,
            jsonb_build_object(
                'tool_name', coalesce(
                    case when length(u.payload #>> '{tool,tool_id}') between 1 and 160
                              and (u.payload #>> '{tool,tool_id}') !~ '[^A-Za-z0-9._:/@+-]'
                        then u.payload #>> '{tool,tool_id}' end,
                    u.operation_type
                ),
                'status', 'unknown_outcome',
                'error_code', u.error_code
            ) || case
                when length(u.payload ->> 'request_id') between 1 and 160
                     and (u.payload ->> 'request_id') !~ '[^A-Za-z0-9._:/@+-]'
                then jsonb_build_object('request_id', u.payload ->> 'request_id')
                else '{}'::jsonb
            end
        from updated u
        where u.operation_type = 'tool.execute.v1' or (u.payload ? 'tool')
        returning 1
    )
    select count(*)::integer into v_count from updated;

    return v_count;
end;
$audit_reconcile$;
revoke all on function public.reconcile_expired_agent_operations(integer)
    from public, anon, authenticated;
grant execute on function public.reconcile_expired_agent_operations(integer)
    to service_role;

commit;
