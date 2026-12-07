begin;

do $$
declare
    v_org uuid := gen_random_uuid();
    v_actor uuid := gen_random_uuid();
    v_request_one uuid := gen_random_uuid();
    v_request_two uuid := gen_random_uuid();
    v_run_one uuid;
    v_run_two uuid;
    v_claim_one jsonb;
    v_claim_two jsonb;
    v_token_one uuid;
    v_token_two uuid;
    v_result boolean;
    v_status text;
    v_finished_at timestamptz;
    v_expiry timestamptz;
begin
    insert into auth.users(id) values (v_actor);
    insert into public.organizations(id, created_by) values (v_org, v_actor);
    insert into public.organization_members(organization_id, user_id, role, status)
    values (v_org, v_actor, 'operator', 'active');

    if has_function_privilege(
        'authenticated',
        'public.finish_agent_run(uuid, uuid, text, uuid, text, text)',
        'execute'
    ) then
        raise exception 'authenticated role must not execute Agent run completion';
    end if;
    if not has_function_privilege(
        'service_role',
        'public.finish_agent_run(uuid, uuid, text, uuid, text, text)',
        'execute'
    ) then
        raise exception 'service_role must execute Agent run completion';
    end if;

    v_run_one := (public.create_or_get_agent_run(
        v_org, v_actor, v_request_one, 1::smallint, repeat('a', 64)
    )->>'run_id')::uuid;
    v_claim_one := public.claim_agent_run(v_org, v_run_one, 'harness-test-worker', 60);
    if v_claim_one->>'outcome' <> 'acquired' then
        raise exception 'first run lease was not acquired: %', v_claim_one;
    end if;
    v_token_one := (v_claim_one->>'lease_token')::uuid;

    v_result := public.finish_agent_run(
        v_org, v_run_one, 'harness-test-worker', v_token_one, 'succeeded', null
    );
    if v_result is not true then
        raise exception 'valid lease owner could not finish Agent run';
    end if;

    select status, finished_at into v_status, v_finished_at
      from public.agent_runs where id = v_run_one and organization_id = v_org;
    if v_status <> 'succeeded' or v_finished_at is null then
        raise exception 'terminal Agent run state was not persisted';
    end if;
    select expires_at into v_expiry
      from public.agent_run_leases where run_id = v_run_one and organization_id = v_org;
    if v_expiry > now() then
        raise exception 'terminal Agent run lease was not released';
    end if;

    -- Identical terminal replay is acknowledged without repeating side effects.
    if public.finish_agent_run(
        v_org, v_run_one, 'harness-test-worker', v_token_one, 'succeeded', null
    ) is not true then
        raise exception 'identical terminal completion was not idempotent';
    end if;
    if public.finish_agent_run(
        v_org, v_run_one, 'harness-test-worker', v_token_one, 'failed', 'LATE_FAILURE'
    ) is not false then
        raise exception 'conflicting terminal replay was unexpectedly accepted';
    end if;

    v_run_two := (public.create_or_get_agent_run(
        v_org, v_actor, v_request_two, 1::smallint, repeat('b', 64)
    )->>'run_id')::uuid;
    v_claim_two := public.claim_agent_run(v_org, v_run_two, 'harness-test-worker', 60);
    if v_claim_two->>'outcome' <> 'acquired' then
        raise exception 'second run lease was not acquired: %', v_claim_two;
    end if;
    v_token_two := (v_claim_two->>'lease_token')::uuid;

    -- Simulate lease takeover/fencing: the previous worker token must be rejected.
    update public.agent_run_leases
       set lease_token = gen_random_uuid()
     where organization_id = v_org and run_id = v_run_two;
    if public.finish_agent_run(
        v_org, v_run_two, 'harness-test-worker', v_token_two, 'failed', 'STALE_WORKER'
    ) is not false then
        raise exception 'stale worker completed a run after losing its lease';
    end if;
    select status into v_status
      from public.agent_runs where id = v_run_two and organization_id = v_org;
    if v_status <> 'running' then
        raise exception 'stale worker changed the durable Agent run status';
    end if;
end;
$$;

rollback;
