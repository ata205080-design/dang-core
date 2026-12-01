begin;

insert into auth.users (id) values
 ('44444444-4444-4444-8444-444444444444'),
 ('55555555-5555-4555-8555-555555555555')
on conflict (id) do nothing;

insert into public.organizations (id, created_by)
values ('eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee', '55555555-5555-4555-8555-555555555555');

insert into public.organization_members (organization_id, user_id, role, status) values
 ('eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee', '44444444-4444-4444-8444-444444444444', 'viewer', 'active'),
 ('eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee', '55555555-5555-4555-8555-555555555555', 'owner', 'active');

insert into public.agent_runs (organization_id, user_id, request_id, status)
values ('eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee', '44444444-4444-4444-8444-444444444444', 'active-run-1', 'running');

insert into public.agent_run_steps (
    organization_id, run_id, step_index, step_type, status
)
select organization_id, id, 0, 'tool', 'running'
  from public.agent_runs
 where organization_id = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee'
   and request_id = 'active-run-1';

insert into public.agent_operations (
    organization_id, actor_user_id, operation_type, idempotency_key,
    request_fingerprint_version, request_fingerprint, request_id, payload
) values (
    'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
    '44444444-4444-4444-8444-444444444444',
    'test.active', 'active-operation-idempotency-001',
    1, repeat('d', 64), 'active-operation-1', '{}'::jsonb
);

insert into public.agent_outbox (
    organization_id, operation_id, event_type, payload
)
select organization_id, id, 'operation.accepted', '{}'::jsonb
  from public.agent_operations
 where organization_id = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee'
   and operation_type = 'test.active';

set local role service_role;
select set_config('request.jwt.claim.role', 'service_role', true);

do $active_work_preflight$
declare
    v_result jsonb;
begin
    v_result := public.inspect_account_deletion_preconditions(
        '44444444-4444-4444-8444-444444444444'
    );
    if v_result->>'can_finalize' <> 'false' then
        raise exception 'Active run/operation must block account deletion: %', v_result;
    end if;
    if not (v_result->'blockers' @> '[{"code":"ACTIVE_AGENT_RUN_STEPS_MUST_SETTLE","count":1}]'::jsonb) then
        raise exception 'Active run-step blocker missing: %', v_result;
    end if;
    if not (v_result->'blockers' @> '[{"code":"ACTIVE_AGENT_OPERATIONS_MUST_SETTLE","count":1}]'::jsonb) then
        raise exception 'Active operation/outbox blocker missing: %', v_result;
    end if;
end;
$active_work_preflight$;

reset role;
rollback;
