begin;

do $test$
declare
    v_org uuid := '11111111-1111-4111-8111-111111111111';
    v_other uuid := '22222222-2222-4222-8222-222222222222';
    v_actor uuid := '33333333-3333-4333-8333-333333333333';
    v_registry uuid := '44444444-4444-4444-8444-444444444444';
    v_version uuid;
    v_run uuid;
    v_lease uuid := '55555555-5555-4555-8555-555555555555';
    v_generation bigint;
    v_record jsonb;
    v_definition jsonb := '{
      "schema_version":1, "workflow_key":"orders.follow_up", "version":1, "trigger":"manual",
      "nodes":[
        {"node_id":"start","kind":"transform","depends_on":[],"config":{"mapping":{"ok":true}}},
        {"node_id":"finish","kind":"terminal","depends_on":["start"],"config":{"outcome":"success"}}
      ]
    }';
begin
    insert into auth.users(id) values (v_actor);
    insert into public.organizations(id) values (v_org), (v_other);
    insert into public.organization_members(organization_id, user_id, role, status)
    values (v_org, v_actor, 'owner', 'active');
    insert into public.workflow_registry(id, organization_id, workflow_key, display_name, is_enabled, required_roles)
    values (v_registry, v_org, 'orders.follow_up', 'Orders', true, array['owner']::text[]);
    v_version := public.create_workflow_definition_version(
        v_org, v_registry, 1, v_definition, repeat('a',64), v_actor
    );

    if has_function_privilege('authenticated', 'public.read_workflow_context(uuid,uuid,text)', 'EXECUTE')
       or has_function_privilege('anon', 'public.read_workflow_context(uuid,uuid,text)', 'EXECUTE')
       or has_function_privilege('authenticated',
           'public.create_workflow_run_with_context(uuid,uuid,uuid,text,text,uuid,text,text,text,text)',
           'EXECUTE')
       or has_function_privilege('authenticated',
           'public.complete_workflow_step_with_context(uuid,uuid,text,uuid,bigint,text,text,text,text,timestamptz,text)',
           'EXECUTE')
       or has_table_privilege('service_role', 'private.workflow_input_context', 'SELECT')
       or has_table_privilege('authenticated', 'private.workflow_output_context', 'SELECT') then
        raise exception 'WORKFLOW_CONTEXT_UNEXPECTED_GRANT';
    end if;

    set local role service_role;
    v_run := public.create_workflow_run_with_context(
        v_org, v_registry, v_version, 'manual', null, v_actor,
        repeat('1',64), repeat('2',64), repeat('3',64), 'v1.test.first'
    );
    if public.create_workflow_run_with_context(
        v_org, v_registry, v_version, 'manual', null, v_actor,
        repeat('1',64), repeat('2',64), repeat('3',64), 'v1.test.replay'
    ) is distinct from v_run then
        raise exception 'WORKFLOW_CONTEXT_REPLAY_ID_MISMATCH';
    end if;
    v_record := public.read_workflow_context(v_org, v_run, null);
    if v_record->>'envelope' is distinct from 'v1.test.first'
       or v_record->>'commitment' is distinct from repeat('3',64)
       or v_record->>'run_key' is distinct from repeat('1',64)
       or public.read_workflow_context(v_other, v_run, null) is not null then
        raise exception 'WORKFLOW_CONTEXT_INPUT_ACCESS_OR_REPLAY_FAILED';
    end if;
    begin
        perform public.create_workflow_run_with_context(
           v_org, v_registry, v_version, 'manual', null, v_actor,
           repeat('1',64), repeat('2',64), repeat('4',64), 'v1.test.conflict'
        );
        raise exception 'WORKFLOW_CONTEXT_CONFLICT_ACCEPTED';
    exception when unique_violation then null;
    end;

    select c.lease_generation into v_generation
    from public.claim_workflow_step(v_org, v_run, 'start', v_lease, 60) c;

    begin
        perform public.complete_workflow_step_with_context(
            v_org, v_run, 'start', v_lease, v_generation + 1,
            'completed', repeat('5',64), null, null, null, 'v1.test.stale'
        );
        raise exception 'WORKFLOW_CONTEXT_STALE_LEASE_ACCEPTED';
    exception when sqlstate '55000' then null;
    end;
    if public.read_workflow_context(v_org, v_run, 'start') is not null then
        raise exception 'WORKFLOW_CONTEXT_PREMATURE_READ';
    end if;

    reset role;
    -- Inject a write conflict after the existing fenced completion. Its state and audit must roll back.
    insert into private.workflow_output_context values (v_org, v_run, 'start', v_generation, 'v1.test.fixture');
    set local role service_role;
    begin
        perform public.complete_workflow_step_with_context(
            v_org, v_run, 'start', v_lease, v_generation,
            'completed', repeat('5',64), null, null, null, 'v1.test.rollback'
        );
        raise exception 'WORKFLOW_CONTEXT_WRITE_CONFLICT_NOT_RAISED';
    exception when unique_violation then null;
    end;
    if public.read_workflow_context(v_org, v_run, 'start') is not null then
        raise exception 'WORKFLOW_CONTEXT_STATE_NOT_ROLLED_BACK';
    end if;

    reset role;
    delete from private.workflow_output_context where organization_id = v_org
        and workflow_run_id = v_run and node_id = 'start';
    set local role service_role;
    if public.complete_workflow_step_with_context(
        v_org, v_run, 'start', v_lease, v_generation,
        'completed', repeat('5',64), null, 'operation:example', null, 'v1.test.output'
    ) is distinct from 'running' then
        raise exception 'WORKFLOW_CONTEXT_FENCED_COMPLETION_FAILED';
    end if;
    v_record := public.read_workflow_context(v_org, v_run, 'start');
    if v_record->>'envelope' is distinct from 'v1.test.output'
       or (v_record->>'generation')::bigint is distinct from v_generation
       or v_record->>'commitment' is distinct from repeat('5',64)
       or public.read_workflow_context(v_other, v_run, 'start') is not null
       or public.read_workflow_context(v_org, v_run, 'finish') is not null then
        raise exception 'WORKFLOW_CONTEXT_OUTPUT_ACCESS_FAILED';
    end if;
    reset role;
end;
$test$;

rollback;
