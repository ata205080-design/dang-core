begin;

create function public.test_fail_tool_dispatch_audit()
returns trigger language plpgsql as $trigger$
begin
    if new.event_type in ('tool.dispatch.completed', 'tool.dispatch.failed')
       and current_setting('test.fail_tool_dispatch_audit', true) = 'on' then
        raise exception 'intentional tool dispatch audit failure';
    end if;
    return new;
end;
$trigger$;
create trigger test_fail_tool_dispatch_audit
    before insert on public.audit_events
    for each row execute function public.test_fail_tool_dispatch_audit();

create function public.test_fail_operation_outbox_insert()
returns trigger language plpgsql as $trigger$
begin
    if current_setting('test.fail_outbox_insert', true) = 'on' then
        raise exception 'intentional outbox failure';
    end if;
    return new;
end;
$trigger$;
create trigger test_fail_operation_outbox_insert
    before insert on public.agent_outbox
    for each row execute function public.test_fail_operation_outbox_insert();

create function public.test_fail_operation_completion()
returns trigger language plpgsql as $trigger$
begin
    if new.status = 'succeeded'
       and current_setting('test.fail_operation_completion', true) = 'on' then
        raise exception 'intentional operation completion persistence failure';
    end if;
    return new;
end;
$trigger$;
create trigger test_fail_operation_completion
    before update on public.agent_operations
    for each row execute function public.test_fail_operation_completion();

do $$
declare
    v_org uuid := gen_random_uuid();
    v_actor uuid := gen_random_uuid();
    v_other_actor uuid := gen_random_uuid();
    v_manager uuid := gen_random_uuid();
    v_foreign_manager uuid := gen_random_uuid();
    v_foreign_org uuid := gen_random_uuid();
    v_operation_id uuid;
    v_other_operation_id uuid;
    v_unleased_operation_id uuid;
    v_persist_failure_operation_id uuid;
    v_result jsonb;
    v_status jsonb;
    v_outbox_first public.agent_outbox%rowtype;
    v_outbox_second public.agent_outbox%rowtype;
    v_claim jsonb;
    v_lease_token uuid;
    v_lease_generation bigint;
    v_renewed jsonb;
    v_other_outbox_id uuid;
begin
    insert into auth.users(id) values
        (v_actor), (v_other_actor), (v_manager), (v_foreign_manager);
    insert into public.organizations(id) values (v_org), (v_foreign_org);
    insert into public.organization_members(organization_id, user_id, role, status)
    values
        (v_org, v_actor, 'operator', 'active'),
        (v_org, v_other_actor, 'operator', 'active'),
        (v_org, v_manager, 'admin', 'active'),
        (v_foreign_org, v_foreign_manager, 'admin', 'active');

    if has_table_privilege('anon', 'public.agent_operations', 'select')
       or has_table_privilege('authenticated', 'public.agent_operations', 'select')
       or has_table_privilege('anon', 'public.agent_outbox', 'select')
       or has_table_privilege('authenticated', 'public.agent_outbox', 'select')
       or has_table_privilege('service_role', 'public.agent_operations', 'select')
       or has_table_privilege('service_role', 'public.agent_outbox', 'select') then
        raise exception 'untrusted roles must not read operation ledger or outbox payloads';
    end if;
    if has_function_privilege(
        'authenticated',
        'public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)',
        'execute'
    ) then
        raise exception 'authenticated role must not execute service-only operation acceptance';
    end if;

    if not has_function_privilege(
        'service_role',
        'public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)',
        'execute'
    ) then
        raise exception 'service_role must execute operation acceptance through its RPC';
    end if;

    -- A failure while inserting the outbox event must roll back the operation row.
    begin
        perform set_config('test.fail_outbox_insert', 'on', true);
        perform public.accept_agent_operation(
            v_org, v_actor, 'inventory.adjust', 'atomic-outbox-test-0001',
            1::smallint, repeat('a', 64), 'request-atomic-1',
            '{"warehouse_id":"WH-1","delta":1}'::jsonb, 5
        );
        raise exception 'expected outbox insert to fail';
    exception when others then
        if sqlerrm <> 'intentional outbox failure' then
            raise exception 'unexpected atomicity-test failure: %', sqlerrm;
        end if;
    end;

    if exists (
        select 1 from public.agent_operations
         where organization_id = v_org
           and actor_user_id = v_actor
           and idempotency_key = 'atomic-outbox-test-0001'
    ) then
        raise exception 'operation row survived failed outbox insert; atomicity broken';
    end if;


    -- Null JSON payloads must fail closed instead of bypassing PL/pgSQL IF checks.
    begin
        perform public.accept_agent_operation(
            v_org, v_actor, 'inventory.adjust', 'null-payload-test-0001',
            1::smallint, repeat('d', 64), 'request-null-payload', null, 5
        );
        raise exception 'null operation payload was unexpectedly accepted';
    exception when others then
        if sqlerrm <> 'Invalid agent operation acceptance request' then
            raise;
        end if;
    end;

    -- First acceptance creates one operation and one outbox event.
    v_result := public.accept_agent_operation(
        v_org, v_actor, 'inventory.adjust', 'inventory-adjust-0000001',
        1::smallint, repeat('b', 64), 'request-1',
        '{"tool":{"tool_id":"inventory.adjust"},"warehouse_id":"WH-1","delta":3}'::jsonb, 5
    );
    if v_result->>'outcome' <> 'accepted' or v_result->>'created' <> 'true' then
        raise exception 'first acceptance did not create an operation: %', v_result;
    end if;
    v_operation_id := (v_result->>'operation_id')::uuid;

    -- Same actor/scope/fingerprint replays; changed fingerprint conflicts.
    v_result := public.accept_agent_operation(
        v_org, v_actor, ' inventory.adjust ', ' inventory-adjust-0000001 ',
        1::smallint, repeat('b', 64), 'request-1-retry',
        '{"warehouse_id":"WH-1","delta":3}'::jsonb, 5
    );
    if v_result->>'outcome' <> 'replayed'
       or (v_result->>'operation_id')::uuid <> v_operation_id then
        raise exception 'same-scope retry did not replay the original operation: %', v_result;
    end if;

    v_result := public.accept_agent_operation(
        v_org, v_actor, 'inventory.adjust', 'inventory-adjust-0000001',
        1::smallint, repeat('c', 64), 'request-1-conflict',
        '{"warehouse_id":"WH-1","delta":4}'::jsonb, 5
    );
    if v_result->>'outcome' <> 'conflict' then
        raise exception 'changed fingerprint was not rejected: %', v_result;
    end if;

    -- A different actor has a distinct operation namespace.
    v_result := public.accept_agent_operation(
        v_org, v_other_actor, 'inventory.adjust', 'inventory-adjust-0000001',
        1::smallint, repeat('b', 64), 'request-2',
        '{"tool":{"tool_id":"inventory.adjust"},"warehouse_id":"WH-1","delta":3}'::jsonb, 5
    );
    if v_result->>'outcome' <> 'accepted' then
        raise exception 'different actor could not use an independent key scope: %', v_result;
    end if;
    v_other_operation_id := (v_result->>'operation_id')::uuid;
    if v_other_operation_id = v_operation_id then
        raise exception 'actor scope returned the same operation identifier';
    end if;

    v_result := public.accept_agent_operation(
        v_org, v_actor, 'inventory.adjust', 'missing-lease-0000001',
        1::smallint, repeat('e', 64), 'request-missing-lease',
        '{"warehouse_id":"WH-1","delta":1}'::jsonb, 5
    );
    if v_result->>'outcome' <> 'accepted' then
        raise exception 'missing-lease test operation was not accepted: %', v_result;
    end if;
    v_unleased_operation_id := (v_result->>'operation_id')::uuid;

    -- Authenticated users can read their own operation status only.
    perform set_config('request.jwt.claim.sub', v_actor::text, true);
    v_status := public.get_agent_operation_status(v_org, v_operation_id);
    if v_status is null
       or (v_status->>'operation_id')::uuid <> v_operation_id
       or v_status->>'status' <> 'accepted' then
        raise exception 'actor could not read own operation status: %', v_status;
    end if;

    -- A different ordinary member must not read another actor's operation.
    perform set_config('request.jwt.claim.sub', v_other_actor::text, true);
    v_status := public.get_agent_operation_status(v_org, v_operation_id);
    if v_status is not null then
        raise exception 'ordinary member read another actor operation: %', v_status;
    end if;

    -- An authorized manager may inspect an operation within the same tenant.
    perform set_config('request.jwt.claim.sub', v_manager::text, true);
    v_status := public.get_agent_operation_status(v_org, v_other_operation_id);
    if v_status is null
       or (v_status->>'operation_id')::uuid <> v_other_operation_id then
        raise exception 'manager could not read tenant operation status: %', v_status;
    end if;

    -- A manager from another tenant cannot inspect this organization's operation.
    perform set_config('request.jwt.claim.sub', v_foreign_manager::text, true);
    begin
        perform public.get_agent_operation_status(v_org, v_operation_id);
        raise exception 'cross-tenant manager lookup unexpectedly succeeded';
    exception
        when insufficient_privilege then
            null;
    end;

    -- Missing authentication must fail closed.
    perform set_config('request.jwt.claim.sub', '', true);
    begin
        perform public.get_agent_operation_status(v_org, v_operation_id);
        raise exception 'unauthenticated operation status lookup unexpectedly succeeded';
    exception
        when insufficient_privilege then
            null;
    end;

    if not has_function_privilege(
        'authenticated',
        'public.get_agent_operation_status(uuid, uuid)',
        'execute'
    ) or has_function_privilege(
        'anon',
        'public.get_agent_operation_status(uuid, uuid)',
        'execute'
    ) then
        raise exception 'operation status RPC grants are not restricted to authenticated users';
    end if;

    -- Outbox delivery can be reclaimed, but a stale lease cannot acknowledge it.
    select * into v_outbox_first
      from public.claim_agent_outbox('outbox-worker-a', 10, 30)
     where operation_id = v_operation_id;
    if v_outbox_first.id is null then
        raise exception 'outbox event was not claimable';
    end if;
    update public.agent_outbox
       set lease_expires_at = now() - interval '1 second'
     where id = v_outbox_first.id;
    select * into v_outbox_second
      from public.claim_agent_outbox('outbox-worker-b', 10, 30)
     where operation_id = v_operation_id;
    if v_outbox_second.id is null
       or v_outbox_second.lease_token = v_outbox_first.lease_token then
        raise exception 'expired outbox lease was not replaced';
    end if;
    if public.complete_agent_outbox(v_outbox_first.id, v_outbox_first.lease_token) then
        raise exception 'stale outbox worker acknowledged a reclaimed event';
    end if;
    if not public.complete_agent_outbox(v_outbox_second.id, v_outbox_second.lease_token) then
        raise exception 'current outbox worker could not acknowledge its event';
    end if;

    -- Operation execution uses a monotonically increasing generation and renews safely.
    v_claim := public.claim_agent_operation(v_org, v_operation_id, 'operation-worker-a', 30);
    if v_claim->>'outcome' <> 'acquired' then
        raise exception 'operation was not claimable: %', v_claim;
    end if;
    v_lease_token := (v_claim->>'lease_token')::uuid;
    v_lease_generation := (v_claim->>'lease_generation')::bigint;
    if v_lease_generation <> 1 then
        raise exception 'first lease generation should be 1, got %', v_lease_generation;
    end if;

    v_renewed := public.renew_agent_operation_lease(
        v_org, v_operation_id, 'operation-worker-a',
        v_lease_token, v_lease_generation, 60
    );
    if v_renewed->>'outcome' <> 'acquired' then
        raise exception 'current operation lease could not be renewed: %', v_renewed;
    end if;

    begin
        perform public.complete_agent_operation(
            v_org, v_operation_id, v_lease_token, v_lease_generation,
            'succeeded', '{"nested":{"api-token":"must-not-persist"}}'::jsonb, null, 30
        );
        raise exception 'sensitive operation result unexpectedly persisted';
    exception when others then
        if sqlerrm <> 'Invalid operation completion state' then
            raise exception 'unexpected sensitive-result completion rejection: %', sqlerrm;
        end if;
    end;

    -- The operation transition and audit append must commit or roll back together.
    begin
        perform set_config('test.fail_tool_dispatch_audit', 'on', true);
        perform public.complete_agent_operation(
            v_org, v_operation_id, v_lease_token, v_lease_generation,
            'succeeded', '{"updated":3}'::jsonb, null, 30
        );
        raise exception 'expected transactional tool audit failure';
    exception when others then
        if sqlerrm <> 'intentional tool dispatch audit failure' then
            raise exception 'unexpected tool audit failure: %', sqlerrm;
        end if;
    end;
    perform set_config('test.fail_tool_dispatch_audit', 'off', true);

    if (select status from public.agent_operations where id = v_operation_id) <> 'running' then
        raise exception 'operation completion survived failed audit append';
    end if;

    if not public.complete_agent_operation(
        v_org, v_operation_id, v_lease_token, v_lease_generation,
        'succeeded', '{"updated":3}'::jsonb, null, 30
    ) then
        raise exception 'current operation lease could not commit success';
    end if;

    if (select count(*) from public.audit_events
         where organization_id = v_org
           and actor_user_id = v_actor
           and event_type = 'tool.dispatch.completed'
           and target_type = 'tool'
           and target_id = 'inventory.adjust'
           and details->>'status' = 'succeeded') <> 1 then
        raise exception 'successful tool operation did not create exactly one audit event';
    end if;

    -- A crashed worker's expired operation becomes unknown_outcome, never auto-retried.
    v_claim := public.claim_agent_operation(v_org, v_other_operation_id, 'operation-worker-b', 30);
    if v_claim->>'outcome' <> 'acquired' then
        raise exception 'second actor operation was not claimable: %', v_claim;
    end if;
    v_lease_token := (v_claim->>'lease_token')::uuid;
    v_lease_generation := (v_claim->>'lease_generation')::bigint;
    update public.agent_operations
       set lease_expires_at = now() - interval '1 second'
     where id = v_other_operation_id;
    begin
        perform set_config('test.fail_tool_dispatch_audit', 'on', true);
        perform public.reconcile_expired_agent_operations(10);
        raise exception 'expected transactional reconciliation audit failure';
    exception when others then
        if sqlerrm <> 'intentional tool dispatch audit failure' then
            raise exception 'unexpected reconciliation audit failure: %', sqlerrm;
        end if;
    end;
    perform set_config('test.fail_tool_dispatch_audit', 'off', true);

    if (select status from public.agent_operations where id = v_other_operation_id) <> 'running' then
        raise exception 'expired operation transition survived failed audit append';
    end if;

    if public.reconcile_expired_agent_operations(10) <> 1 then
        raise exception 'expired operation recovery did not quarantine exactly one row';
    end if;
    if not exists (
        select 1 from public.audit_events
         where organization_id = v_org
           and actor_user_id = v_other_actor
           and event_type = 'tool.dispatch.failed'
           and target_type = 'tool'
           and target_id = 'inventory.adjust'
           and details->>'status' = 'unknown_outcome'
           and details->>'error_code' = 'WORKER_LEASE_EXPIRED_OUTCOME_UNKNOWN'
    ) then
        raise exception 'expired operation reconciliation was not audited';
    end if;
    if public.complete_agent_operation(
        v_org, v_other_operation_id, v_lease_token, v_lease_generation,
        'succeeded', '{"updated":99}'::jsonb, null, 30
    ) then
        raise exception 'expired worker was allowed to commit after recovery';
    end if;
    if (select status from public.agent_operations where id = v_other_operation_id)
       <> 'unknown_outcome' then
        raise exception 'expired operation was not persisted as unknown_outcome';
    end if;

    begin
        perform public.resolve_unknown_agent_operation(
            v_org, v_other_operation_id, v_actor, 'final_failure', null,
            'Attempted unauthorized resolution'
        );
        raise exception 'non-manager unexpectedly resolved an unknown outcome';
    exception when insufficient_privilege then
        null;
    end;

    begin
        perform public.resolve_unknown_agent_operation(
            v_org, v_other_operation_id, v_manager, 'succeeded',
            '{"session":{"authorization":"must-not-persist"}}'::jsonb,
            'Sensitive result rejection test'
        );
        raise exception 'sensitive manager resolution unexpectedly persisted';
    exception when others then
        if sqlerrm <> 'Invalid unknown-outcome resolution' then
            raise exception 'unexpected sensitive-result resolution rejection: %', sqlerrm;
        end if;
    end;

    if not public.resolve_unknown_agent_operation(
        v_org, v_other_operation_id, v_manager, 'final_failure', null,
        'External inventory ledger confirms the action did not occur'
    ) then
        raise exception 'authorized manager could not resolve unknown outcome';
    end if;
    if (select status from public.agent_operations where id = v_other_operation_id)
       <> 'final_failure' then
        raise exception 'manager resolution did not persist final_failure';
    end if;
    if not exists (
        select 1 from public.audit_events
         where organization_id = v_org
           and actor_user_id = v_manager
           and event_type = 'agent.operation.outcome_resolved'
           and target_id = v_other_operation_id::text
    ) then
        raise exception 'manager resolution was not audited';
    end if;

    v_claim := public.claim_agent_operation(
        v_org, v_unleased_operation_id, 'missing-lease-worker', 30
    );
    if v_claim->>'outcome' <> 'acquired' then
        raise exception 'missing-lease test operation was not initially claimed: %', v_claim;
    end if;
    update public.agent_operations
       set lease_token = null,
           lease_worker_id = null,
           lease_expires_at = null
     where organization_id = v_org
       and id = v_unleased_operation_id;
    v_claim := public.claim_agent_operation(
        v_org, v_unleased_operation_id, 'replacement-worker', 30
    );
    if v_claim->>'outcome' <> 'unknown_outcome'
       or (select status from public.agent_operations where id = v_unleased_operation_id)
          <> 'unknown_outcome' then
        raise exception 'running operation without a lease was not quarantined: %', v_claim;
    end if;



    -- Simulate a successful external side effect followed by a database failure
    -- while committing the result. The transaction must leave the operation
    -- running; after lease expiry it is quarantined, never retried.
    v_result := public.accept_agent_operation(
        v_org, v_actor, 'inventory.adjust', 'persistence-failure-test-0001',
        1::smallint, repeat('f', 64), 'request-persistence-failure',
        '{"warehouse_id":"WH-FAIL","delta":7}'::jsonb, 5
    );
    if v_result->>'outcome' <> 'accepted' then
        raise exception 'persistence-failure operation was not accepted: %', v_result;
    end if;
    v_persist_failure_operation_id := (v_result->>'operation_id')::uuid;
    v_claim := public.claim_agent_operation(
        v_org, v_persist_failure_operation_id, 'persistence-failure-worker', 30
    );
    if v_claim->>'outcome' <> 'acquired' then
        raise exception 'persistence-failure operation was not claimed: %', v_claim;
    end if;
    v_lease_token := (v_claim->>'lease_token')::uuid;
    v_lease_generation := (v_claim->>'lease_generation')::bigint;

    begin
        perform set_config('test.fail_operation_completion', 'on', true);
        perform public.complete_agent_operation(
            v_org, v_persist_failure_operation_id, v_lease_token, v_lease_generation,
            'succeeded', '{"updated":7}'::jsonb, null, 30
        );
        raise exception 'expected operation completion persistence failure';
    exception when others then
        if sqlerrm <> 'intentional operation completion persistence failure' then
            raise exception 'unexpected completion persistence failure: %', sqlerrm;
        end if;
    end;
    perform set_config('test.fail_operation_completion', 'off', true);

    if (select status from public.agent_operations
         where id = v_persist_failure_operation_id) <> 'running' then
        raise exception 'failed completion transaction changed operation state';
    end if;

    update public.agent_operations
       set lease_expires_at = clock_timestamp() - interval '1 second'
     where id = v_persist_failure_operation_id;
    if public.reconcile_expired_agent_operations(10) <> 1 then
        raise exception 'persistence-failure operation was not quarantined after lease expiry';
    end if;
    if public.complete_agent_operation(
        v_org, v_persist_failure_operation_id, v_lease_token, v_lease_generation,
        'succeeded', '{"updated":7}'::jsonb, null, 30
    ) then
        raise exception 'stale worker committed after persistence failure recovery';
    end if;
    if (select status from public.agent_operations
         where id = v_persist_failure_operation_id) <> 'unknown_outcome' then
        raise exception 'persistence-failure operation did not remain quarantined';
    end if;

    -- Repeated worker crashes must eventually dead-letter the outbox event.
    select id into v_other_outbox_id
      from public.agent_outbox
     where operation_id = v_other_operation_id;
    update public.agent_outbox
       set status = 'processing',
           attempt_count = max_attempts,
           lease_token = gen_random_uuid(),
           lease_worker_id = 'crashed-worker',
           lease_expires_at = now() - interval '1 second'
     where id = v_other_outbox_id;
    perform public.claim_agent_outbox('dead-letter-sweeper', 10, 30);
    if (select status from public.agent_outbox where id = v_other_outbox_id)
       <> 'dead_letter' then
        raise exception 'exhausted outbox event was not dead-lettered';
    end if;
end;
$$;

drop trigger test_fail_tool_dispatch_audit on public.audit_events;
drop trigger test_fail_operation_outbox_insert on public.agent_outbox;
drop function public.test_fail_operation_outbox_insert();
drop trigger test_fail_operation_completion on public.agent_operations;
drop function public.test_fail_operation_completion();

rollback;
