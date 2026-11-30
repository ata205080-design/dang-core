\set ON_ERROR_STOP on
begin;

do $$
declare
    v_org uuid := gen_random_uuid();
    v_user uuid := gen_random_uuid();
    v_success_run uuid := gen_random_uuid();
    v_failure_run uuid := gen_random_uuid();
    v_blocked_run uuid := gen_random_uuid();
    v_cancelled_run uuid := gen_random_uuid();
    v_success_lease jsonb;
    v_failure_lease jsonb;
    v_blocked_lease jsonb;
    v_cancelled_lease jsonb;
    v_success_token uuid;
    v_failure_token uuid;
    v_blocked_token uuid;
    v_cancelled_token uuid;
    v_completed boolean;
    v_status text;
    v_expiry timestamptz;
begin
    insert into auth.users (id) values (v_user);
    insert into public.organizations (id, created_by) values (v_org, v_user);

    insert into public.agent_runs (id, organization_id, user_id, request_id, status)
    values
        (v_success_run, v_org, v_user, 'terminal-success-' || gen_random_uuid()::text, 'queued'),
        (v_failure_run, v_org, v_user, 'terminal-failure-' || gen_random_uuid()::text, 'queued'),
        (v_blocked_run, v_org, v_user, 'terminal-blocked-' || gen_random_uuid()::text, 'queued'),
        (v_cancelled_run, v_org, v_user, 'terminal-cancelled-' || gen_random_uuid()::text, 'queued');

    v_success_lease := public.claim_agent_run(v_org, v_success_run, 'worker-terminal', 60);
    v_failure_lease := public.claim_agent_run(v_org, v_failure_run, 'worker-terminal', 60);
    v_blocked_lease := public.claim_agent_run(v_org, v_blocked_run, 'worker-terminal', 60);
    v_cancelled_lease := public.claim_agent_run(v_org, v_cancelled_run, 'worker-terminal', 60);
    if v_success_lease->>'outcome' <> 'acquired'
       or v_failure_lease->>'outcome' <> 'acquired'
       or v_blocked_lease->>'outcome' <> 'acquired'
       or v_cancelled_lease->>'outcome' <> 'acquired' then
        raise exception 'Could not acquire test run leases';
    end if;
    v_success_token := (v_success_lease->>'lease_token')::uuid;
    v_failure_token := (v_failure_lease->>'lease_token')::uuid;
    v_blocked_token := (v_blocked_lease->>'lease_token')::uuid;
    v_cancelled_token := (v_cancelled_lease->>'lease_token')::uuid;

    v_completed := public.complete_agent_run(
        v_org, v_success_run, 'worker-terminal', v_success_token,
        'succeeded', null, 'Inventory count completed'
    );
    if not v_completed then
        raise exception 'Current lease owner could not complete successful run';
    end if;

    select status into v_status from public.agent_runs
     where organization_id = v_org and id = v_success_run;
    select expires_at into v_expiry from public.agent_run_leases
     where organization_id = v_org and run_id = v_success_run;
    if v_status <> 'succeeded' or v_expiry > now() then
        raise exception 'Successful completion did not atomically finish and release lease';
    end if;

    if public.complete_agent_run(
        v_org, v_success_run, 'worker-terminal', v_success_token,
        'succeeded', null, 'duplicate'
    ) then
        raise exception 'Terminal run completion must not be replayed';
    end if;

    v_completed := public.complete_agent_run(
        v_org, v_failure_run, 'worker-terminal', gen_random_uuid(),
        'failed', 'TOOL_TIMEOUT', null
    );
    if v_completed then
        raise exception 'A stale or foreign fencing token completed the run';
    end if;

    v_completed := public.complete_agent_run(
        v_org, v_failure_run, 'worker-terminal', v_failure_token,
        'failed', 'TOOL_TIMEOUT', null
    );
    if not v_completed then
        raise exception 'Current lease owner could not complete failed run';
    end if;

    select status into v_status from public.agent_runs
     where organization_id = v_org and id = v_failure_run;
    if v_status <> 'failed' then
        raise exception 'Failed completion did not persist terminal status';
    end if;

    v_completed := public.complete_agent_run(
        v_org, v_blocked_run, 'worker-terminal', v_blocked_token,
        'blocked', 'APPROVAL_REJECTED', 'Approval was rejected'
    );
    if not v_completed then
        raise exception 'Current lease owner could not block rejected run';
    end if;
    select status into v_status from public.agent_runs
     where organization_id = v_org and id = v_blocked_run;
    if v_status <> 'blocked' then
        raise exception 'Blocked completion did not persist blocked status';
    end if;

    v_completed := public.complete_agent_run(
        v_org, v_cancelled_run, 'worker-terminal', v_cancelled_token,
        'cancelled', 'RUN_CANCELLED', 'Run cancelled by authorized actor'
    );
    if not v_completed then
        raise exception 'Current lease owner could not cancel run';
    end if;
    select status into v_status from public.agent_runs
     where organization_id = v_org and id = v_cancelled_run;
    if v_status <> 'cancelled' then
        raise exception 'Cancelled completion did not persist cancelled status';
    end if;

    begin
        perform public.complete_agent_run(
            v_org, v_failure_run, 'worker-terminal', v_failure_token,
            'blocked', null, null
        );
        raise exception 'Non-success terminal status without error code was accepted';
    exception when sqlstate '22023' then
        null;
    end;

    begin
        perform public.complete_agent_run(
            v_org, v_failure_run, 'worker-terminal', v_failure_token,
            'running', null, null
        );
        raise exception 'Non-terminal status was accepted as completion';
    exception when sqlstate '22023' then
        null;
    end;

    begin
        perform public.complete_agent_run(
            v_org, v_failure_run, 'worker-terminal', v_failure_token,
            null, null, null
        );
        raise exception 'Null terminal status was accepted as completion';
    exception when sqlstate '22023' then
        null;
    end;
end;
$$;

rollback;
