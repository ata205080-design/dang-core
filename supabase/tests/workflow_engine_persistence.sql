begin;

do $$
declare
    v_org uuid := '11111111-1111-4111-8111-111111111111';
    v_other_org uuid := '22222222-2222-4222-8222-222222222222';
    v_actor uuid := '33333333-3333-4333-8333-333333333333';
    v_viewer uuid := '44444444-4444-4444-8444-444444444444';
    v_registry uuid := '55555555-5555-4555-8555-555555555555';
    v_other_registry uuid := '66666666-6666-4666-8666-666666666666';
    v_definition jsonb := '{
      "schema_version": 1,
      "workflow_key": "orders.follow_up",
      "version": 1,
      "trigger": "manual",
      "nodes": [
        {"node_id":"start","kind":"transform","depends_on":[],"config":{"mapping":{"status":"new"}}},
        {"node_id":"finish","kind":"terminal","depends_on":["start"],"config":{"outcome":"success"}}
      ]
    }'::jsonb;
    v_version_id uuid;
    v_version2_id uuid;
    v_other_version_id uuid;
    v_other_run_id uuid;
    v_run_id uuid;
    v_replay_id uuid;
    v_claim record;
    v_finished_status text;
    v_failed boolean;
    v_count integer;
    v_wait_definition jsonb := '{
      "schema_version": 1,
      "workflow_key": "orders.follow_up",
      "version": 3,
      "trigger": "manual",
      "nodes": [
        {"node_id":"pause","kind":"wait","depends_on":[],"config":{"delay_seconds":5}},
        {"node_id":"finish","kind":"terminal","depends_on":["pause"],"config":{"outcome":"success"}}
      ]
    }'::jsonb;
    v_wait_version_id uuid;
    v_wait_run_id uuid;
    v_wait_claim record;
    v_wait_status text;
begin
    insert into auth.users(id) values (v_actor), (v_viewer);
    insert into public.organizations(id) values (v_org), (v_other_org);
    insert into public.organization_members(organization_id, user_id, role, status)
    values
        (v_org, v_actor, 'owner', 'active'),
        (v_org, v_viewer, 'viewer', 'active');
    insert into public.workflow_registry(
        id, organization_id, workflow_key, display_name, is_enabled, required_roles
    ) values
        (v_registry, v_org, 'orders.follow_up', 'Orders follow up', true,
         array['owner', 'admin']::text[]),
        (v_other_registry, v_other_org, 'orders.follow_up', 'Other org workflow', true,
         array['owner', 'admin']::text[]);

    v_version_id := public.create_workflow_definition_version(
        v_org, v_registry, 1, v_definition, repeat('a', 64), v_actor
    );
    if v_version_id is null then
        raise exception 'WORKFLOW_TEST_VERSION_NOT_CREATED';
    end if;
    if public.create_workflow_definition_version(
        v_org, v_registry, 1, v_definition, repeat('a', 64), v_actor
    ) <> v_version_id then
        raise exception 'WORKFLOW_TEST_VERSION_REPLAY_NOT_IDEMPOTENT';
    end if;

    v_failed := false;
    begin
        perform public.create_workflow_definition_version(
            v_org, v_registry, 1,
            jsonb_set(v_definition, '{display_name}', '"mutated"'::jsonb),
            repeat('a', 64), v_actor
        );
    exception when unique_violation then
        v_failed := true;
    end;
    if not v_failed then
        raise exception 'WORKFLOW_TEST_VERSION_MUTATION_WAS_ACCEPTED';
    end if;

    v_version2_id := public.create_workflow_definition_version(
        v_org, v_registry, 2, jsonb_set(v_definition, '{version}', '2'::jsonb), repeat('b', 64), v_actor
    );

    v_failed := false;
    begin
        perform public.create_workflow_definition_version(
            v_org, v_registry, 2, jsonb_set(v_definition, '{version}', '2'::jsonb), repeat('c', 64), v_viewer
        );
    exception when insufficient_privilege then
        v_failed := true;
    end;
    if not v_failed then
        raise exception 'WORKFLOW_TEST_VIEWER_CREATED_DEFINITION';
    end if;

    v_failed := false;
    begin
        perform public.create_workflow_run(
            v_org, v_registry, v_version_id, 'event', 'event:test-mismatch',
            v_actor, repeat('9', 64), repeat('8', 64), repeat('8', 64)
        );
    exception when invalid_parameter_value then
        v_failed := true;
    end;
    if not v_failed then
        raise exception 'WORKFLOW_TEST_TRIGGER_KIND_MISMATCH_ACCEPTED';
    end if;

    v_failed := false;
    begin
        perform public.create_workflow_run(
            v_org, v_registry, v_version_id, 'event', 'event:missing-context',
            null, repeat('6', 64), repeat('7', 64), null
        );
    exception when invalid_parameter_value then
        v_failed := true;
    end;
    if not v_failed then
        raise exception 'WORKFLOW_TEST_EVENT_WITHOUT_CONTEXT_DIGEST_ACCEPTED';
    end if;

    v_run_id := public.create_workflow_run(
        v_org, v_registry, v_version_id, 'manual', 'manual:test-1',
        v_actor, repeat('d', 64), repeat('e', 64), repeat('9', 64)
    );
    if v_run_id is null then
        raise exception 'WORKFLOW_TEST_RUN_NOT_CREATED';
    end if;
    v_replay_id := public.create_workflow_run(
        v_org, v_registry, v_version_id, 'manual', 'manual:test-1',
        v_actor, repeat('d', 64), repeat('e', 64), repeat('9', 64)
    );
    if v_replay_id <> v_run_id then
        raise exception 'WORKFLOW_TEST_RUN_REPLAY_NOT_IDEMPOTENT';
    end if;

    v_failed := false;
    begin
        perform public.create_workflow_run(
            v_org, v_registry, v_version2_id, 'manual', 'manual:test-version-conflict',
            v_actor, repeat('d', 64), repeat('e', 64), repeat('9', 64)
        );
    exception when unique_violation then
        v_failed := true;
    end;
    if not v_failed then
        raise exception 'WORKFLOW_TEST_IDEMPOTENCY_VERSION_CONFLICT_NOT_REJECTED';
    end if;

    v_failed := false;
    begin
        perform public.create_workflow_run(
            v_org, v_registry, v_version_id, 'manual', 'manual:test-1',
            v_actor, repeat('d', 64), repeat('f', 64), repeat('9', 64)
        );
    exception when unique_violation then
        v_failed := true;
    end;
    if not v_failed then
        raise exception 'WORKFLOW_TEST_IDEMPOTENCY_CONFLICT_NOT_REJECTED';
    end if;

    v_failed := false;
    begin
        perform public.create_workflow_run(
            v_other_org, v_registry, v_version_id, 'manual', 'manual:cross-tenant',
            v_actor, repeat('1', 64), repeat('2', 64), repeat('2', 64)
        );
    exception when insufficient_privilege or no_data_found then
        v_failed := true;
    end;
    if not v_failed then
        raise exception 'WORKFLOW_TEST_CROSS_TENANT_RUN_ACCEPTED';
    end if;

    v_failed := false;
    begin
        perform * from public.claim_workflow_step(
            v_org, v_run_id, 'finish',
            '77777777-7777-4777-8777-777777777777', 60
        );
    exception when sqlstate '55000' then
        v_failed := true;
    end;
    if not v_failed then
        raise exception 'WORKFLOW_TEST_DEPENDENCY_BYPASS_ACCEPTED';
    end if;

    select * into v_claim from public.claim_workflow_step(
        v_org, v_run_id, 'start',
        '88888888-8888-4888-8888-888888888888', 60
    );
    if v_claim.lease_generation <> 1 or v_claim.attempt <> 1 then
        raise exception 'WORKFLOW_TEST_INITIAL_LEASE_INVALID';
    end if;

    v_failed := false;
    begin
        perform public.complete_workflow_step(
            v_org, v_run_id, 'start',
            '99999999-9999-4999-8999-999999999999',
            v_claim.lease_generation, 'completed', repeat('a', 64), null
        );
    exception when sqlstate '55000' then
        v_failed := true;
    end;
    if not v_failed then
        raise exception 'WORKFLOW_TEST_STALE_LEASE_ACCEPTED';
    end if;

    v_finished_status := public.complete_workflow_step(
        v_org, v_run_id, 'start',
        '88888888-8888-4888-8888-888888888888',
        v_claim.lease_generation, 'completed', repeat('a', 64),
        null, 'workflow-output:run/start'
    );
    if v_finished_status <> 'running' then
        raise exception 'WORKFLOW_TEST_INTERMEDIATE_RUN_STATUS_INVALID';
    end if;

    select * into v_claim from public.claim_workflow_step(
        v_org, v_run_id, 'finish',
        'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 60
    );
    v_finished_status := public.complete_workflow_step(
        v_org, v_run_id, 'finish',
        'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
        v_claim.lease_generation, 'completed', repeat('b', 64),
        null, 'workflow-output:run/finish'
    );
    if v_finished_status <> 'completed' then
        raise exception 'WORKFLOW_TEST_RUN_NOT_COMPLETED';
    end if;

    select count(*) into v_count from public.workflow_step_runs
     where organization_id = v_org and workflow_run_id = v_run_id
       and status = 'completed';
    if v_count <> 2 then
        raise exception 'WORKFLOW_TEST_STEP_COMPLETION_MISMATCH';
    end if;

    if not exists (
        select 1 from public.workflow_runs
         where organization_id = v_org and id = v_run_id and status = 'completed'
    ) then
        raise exception 'WORKFLOW_TEST_RUN_COMPLETION_NOT_PERSISTED';
    end if;

    if (select trigger_context_digest from public.workflow_runs
         where organization_id = v_org and id = v_run_id) <> repeat('9', 64) then
        raise exception 'WORKFLOW_TEST_TRIGGER_CONTEXT_DIGEST_NOT_PERSISTED';
    end if;
    if (select output_ref from public.workflow_step_runs
         where organization_id = v_org and workflow_run_id = v_run_id and node_id = 'start')
       is distinct from 'workflow-output:run/start'
       or (select output_ref from public.workflow_step_runs
         where organization_id = v_org and workflow_run_id = v_run_id and node_id = 'finish')
       is distinct from 'workflow-output:run/finish' then
        raise exception 'WORKFLOW_TEST_OUTPUT_REFERENCE_NOT_PERSISTED';
    end if;

    v_replay_id := public.create_workflow_run(
        v_org, v_registry, v_version_id, 'manual', 'manual:test-cancel',
        v_actor, repeat('3', 64), repeat('4', 64), repeat('7', 64)
    );
    if not public.cancel_workflow_run(v_org, v_replay_id, v_actor) then
        raise exception 'WORKFLOW_TEST_CANCEL_FAILED';
    end if;
    if (select status from public.workflow_runs where id = v_replay_id) <> 'cancelled' then
        raise exception 'WORKFLOW_TEST_CANCEL_STATUS_NOT_PERSISTED';
    end if;

    select count(*) into v_count from public.audit_events
     where organization_id = v_org
       and event_type in (
           'workflow.definition.created', 'workflow.run.admitted',
           'workflow.step.started', 'workflow.step.completed',
           'workflow.run.completed', 'workflow.run.cancelled'
       );
    if v_count <> 10 then
        raise exception 'WORKFLOW_TEST_AUDIT_EVENT_COUNT_MISMATCH: %', v_count;
    end if;

    -- Tenant deletion must cascade through registry, definitions, runs, and steps.
    insert into public.organization_members(organization_id, user_id, role, status)
    values (v_other_org, v_actor, 'owner', 'active');

    v_other_version_id := public.create_workflow_definition_version(
        v_other_org, v_other_registry, 1, v_definition, repeat('d', 64), v_actor
    );
    v_other_run_id := public.create_workflow_run(
        v_other_org, v_other_registry, v_other_version_id, 'manual',
        'manual:tenant-delete', v_actor, repeat('5', 64), repeat('6', 64), repeat('6', 64)
    );

    delete from public.organizations where id = v_other_org;

    if exists (
        select 1 from public.workflow_definition_versions
         where organization_id = v_other_org
    ) or exists (
        select 1 from public.workflow_runs where organization_id = v_other_org
    ) or exists (
        select 1 from public.workflow_step_runs where organization_id = v_other_org
    ) then
        raise exception 'WORKFLOW_TEST_TENANT_DELETE_DID_NOT_CASCADE';
    end if;


    -- Durable wait deadlines are persisted and released only after they are due.
    v_wait_version_id := public.create_workflow_definition_version(
        v_org, v_registry, 3, v_wait_definition, repeat('c', 64), v_actor
    );
    v_wait_run_id := public.create_workflow_run(
        v_org, v_registry, v_wait_version_id, 'manual', 'manual:durable-wait',
        v_actor, repeat('8', 64), repeat('7', 64), repeat('6', 64)
    );
    select * into v_wait_claim from public.claim_workflow_step(
        v_org, v_wait_run_id, 'pause',
        'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', 60
    );
    v_wait_status := public.complete_workflow_step(
        v_org, v_wait_run_id, 'pause',
        'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
        v_wait_claim.lease_generation, 'waiting', repeat('c', 64), null, null,
        now() + interval '30 seconds'
    );
    if v_wait_status <> 'waiting' or not exists (
        select 1 from public.workflow_step_runs
         where organization_id = v_org and workflow_run_id = v_wait_run_id
           and node_id = 'pause' and status = 'waiting'
           and resume_at > now()
    ) then
        raise exception 'WORKFLOW_TEST_WAIT_DEADLINE_NOT_PERSISTED';
    end if;
    if public.release_due_workflow_waits(10) <> 0 then
        raise exception 'WORKFLOW_TEST_FUTURE_WAIT_RELEASED_EARLY';
    end if;
    update public.workflow_step_runs
       set resume_at = now() - interval '1 second'
     where organization_id = v_org and workflow_run_id = v_wait_run_id and node_id = 'pause';
    if public.release_due_workflow_waits(10) <> 1 then
        raise exception 'WORKFLOW_TEST_DUE_WAIT_NOT_RELEASED';
    end if;
    if not exists (
        select 1 from public.workflow_step_runs
         where organization_id = v_org and workflow_run_id = v_wait_run_id
           and node_id = 'pause' and status = 'pending' and resume_at is null
    ) then
        raise exception 'WORKFLOW_TEST_WAIT_RELEASE_STATE_INVALID';
    end if;
    select * into v_wait_claim from public.claim_workflow_step(
        v_org, v_wait_run_id, 'pause',
        'cccccccc-cccc-4ccc-8ccc-cccccccccccc', 60
    );
    v_wait_status := public.complete_workflow_step(
        v_org, v_wait_run_id, 'pause',
        'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
        v_wait_claim.lease_generation, 'completed', repeat('d', 64), null, null
    );
    select * into v_wait_claim from public.claim_workflow_step(
        v_org, v_wait_run_id, 'finish',
        'dddddddd-dddd-4ddd-8ddd-dddddddddddd', 60
    );
    v_wait_status := public.complete_workflow_step(
        v_org, v_wait_run_id, 'finish',
        'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
        v_wait_claim.lease_generation, 'completed', repeat('e', 64), null, null
    );
    if v_wait_status <> 'completed' then
        raise exception 'WORKFLOW_TEST_WAIT_RUN_DID_NOT_COMPLETE';
    end if;
    if not exists (
        select 1 from public.audit_events
         where organization_id = v_org and event_type = 'workflow.step.resumed'
           and target_id = v_wait_run_id::text
    ) then
        raise exception 'WORKFLOW_TEST_WAIT_RESUME_AUDIT_MISSING';
    end if;

    if has_table_privilege('authenticated', 'public.workflow_runs', 'INSERT') then
        raise exception 'WORKFLOW_TEST_AUTHENTICATED_WRITE_GRANT_PRESENT';
    end if;
    if has_function_privilege(
        'authenticated',
        'public.create_workflow_run(uuid,uuid,uuid,text,text,uuid,text,text,text)',
        'EXECUTE'
    ) then
        raise exception 'WORKFLOW_TEST_AUTHENTICATED_RPC_GRANT_PRESENT';
    end if;
    if has_function_privilege(
        'authenticated',
        'public.create_workflow_run(uuid,uuid,uuid,text,text,uuid,text,text,text)',
        'EXECUTE'
    ) or has_function_privilege(
        'authenticated',
        'public.complete_workflow_step(uuid,uuid,text,uuid,bigint,text,text,text,text,timestamp with time zone)',
        'EXECUTE'
    ) then
        raise exception 'WORKFLOW_TEST_AUTHENTICATED_CONTEXT_RPC_GRANT_PRESENT';
    end if;

    if not (select relrowsecurity and relforcerowsecurity
              from pg_class where oid = 'public.workflow_runs'::regclass) then
        raise exception 'WORKFLOW_TEST_RLS_NOT_FORCED';
    end if;
end;
$$;

rollback;
