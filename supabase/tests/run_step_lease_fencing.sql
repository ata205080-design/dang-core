\set ON_ERROR_STOP on
begin;

do $$
declare
    v_org uuid := gen_random_uuid();
    v_user uuid := gen_random_uuid();
    v_run uuid := gen_random_uuid();
    v_first jsonb;
    v_second jsonb;
    v_old_token uuid;
    v_new_token uuid;
    v_saved boolean;
    v_checkpoint_payload jsonb;
    v_resume_state jsonb;
begin
    insert into auth.users (id) values (v_user);
    insert into public.organizations (id, created_by) values (v_org, v_user);
    insert into public.agent_runs (id, organization_id, user_id, request_id, status)
    values (v_run, v_org, v_user, 'lease-fencing-test', 'queued');

    v_first := public.claim_agent_run(v_org, v_run, 'worker-a', 60);
    if v_first->>'outcome' <> 'acquired' then
        raise exception 'First worker could not claim run';
    end if;
    v_old_token := (v_first->>'lease_token')::uuid;

    v_saved := public.record_agent_run_step(
        v_org, v_run, 0, 'tool', 'inventory.read', null, 'pending',
        '{"input":"safe"}'::jsonb, '{}'::jsonb, 'step-lease-key-0001',
        null, null, null
    );
    if not v_saved then
        raise exception 'Initial pending step was not inserted';
    end if;

    begin
        perform public.record_agent_run_step(
            v_org, v_run, 0, 'tool', 'inventory.read', null, 'pending',
            '{"input":"tampered"}'::jsonb, '{}'::jsonb, null,
            null, null, null
        );
        raise exception 'Pending-step update without lease unexpectedly succeeded';
    exception when insufficient_privilege then
        null;
    end;

    v_saved := public.record_agent_run_step(
        v_org, v_run, 0, 'tool', 'inventory.read', null, 'pending',
        '{"input":"safe"}'::jsonb, '{}'::jsonb, null,
        null, v_old_token, null
    );
    if not v_saved then
        raise exception 'Current lease owner could not update pending step';
    end if;

    v_checkpoint_payload := jsonb_build_object(
        'schema_version', 1,
        'snapshot', jsonb_build_object(
            'run_id', v_run,
            'organization_id', v_org,
            'actor_id', v_user,
            'request_id', gen_random_uuid(),
            'state', 'running',
            'version', 2,
            'checkpoint_version', 1,
            'current_step_id', 'step_1',
            'checkpoint', jsonb_build_object('cursor', 3, 'completed', jsonb_build_array('lookup'))
        )
    );
    v_saved := public.record_agent_run_step(
        v_org, v_run, 1, 'harness.checkpoint.v1', null, null, 'succeeded',
        '{"kind":"harness.checkpoint.v1","schema_version":1,"checkpoint_version":1}'::jsonb,
        v_checkpoint_payload, null, null, v_old_token, null
    );
    if not v_saved then
        raise exception 'Active lease owner could not persist Harness checkpoint';
    end if;

    v_resume_state := public.get_agent_run_resume_state(v_org, v_run);
    if v_resume_state->>'run_id' <> v_run::text
       or jsonb_array_length(v_resume_state->'steps') <> 2
       or v_resume_state->'steps'->1->>'step_type' <> 'harness.checkpoint.v1'
       or v_resume_state->'steps'->1->'output_snapshot'->>'schema_version' <> '1'
       or v_resume_state->'steps'->1->'output_snapshot'->'snapshot'->>'organization_id' <> v_org::text
       or v_resume_state->'steps'->1->'output_snapshot'->'snapshot'->'checkpoint'->>'cursor' <> '3' then
        raise exception 'Harness checkpoint did not round-trip through run resume RPC';
    end if;

    update public.agent_run_leases
       set expires_at = now() - interval '1 second'
     where organization_id = v_org and run_id = v_run;

    v_second := public.claim_agent_run(v_org, v_run, 'worker-b', 60);
    if v_second->>'outcome' <> 'acquired' then
        raise exception 'Second worker could not reclaim expired run lease';
    end if;
    v_new_token := (v_second->>'lease_token')::uuid;
    if v_new_token = v_old_token then
        raise exception 'Reclaimed lease did not rotate fencing token';
    end if;

    begin
        perform public.record_agent_run_step(
            v_org, v_run, 0, 'tool', 'inventory.read', null, 'pending',
            '{"input":"stale-downgrade"}'::jsonb, '{}'::jsonb, null,
            null, v_old_token, null
        );
        raise exception 'Stale worker downgraded step to pending';
    exception when insufficient_privilege then
        null;
    end;

    v_saved := public.record_agent_run_step(
        v_org, v_run, 0, 'tool', 'inventory.read', null, 'running',
        '{"input":"safe"}'::jsonb, '{}'::jsonb, null,
        null, v_new_token, null
    );
    if not v_saved then
        raise exception 'Current lease owner could not advance step';
    end if;
end;
$$;

rollback;
