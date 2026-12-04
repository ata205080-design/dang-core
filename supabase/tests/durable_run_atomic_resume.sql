\set ON_ERROR_STOP on
begin;

do $security$
declare
    v_function oid := 'public.resume_agent_run(uuid,uuid,uuid,uuid,text,integer,integer,integer,text)'::regprocedure;
    v_owner_matches boolean;
    v_is_definer boolean;
    v_fixed_search_path boolean;
    v_public_execute boolean;
begin
    select
        p.proowner = (select oid from pg_roles where rolname = current_user),
        p.prosecdef,
        coalesce(p.proconfig, array[]::text[]) @> array['search_path=""']::text[],
        exists (
            select 1
              from aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) acl
             where acl.grantee = 0
               and acl.privilege_type = 'EXECUTE'
        )
      into v_owner_matches, v_is_definer, v_fixed_search_path, v_public_execute
      from pg_proc p
     where p.oid = v_function;

    if not v_owner_matches then
        raise exception 'SECURITY DEFINER owner differs from migration executor for %', v_function::regprocedure;
    end if;
    if not v_is_definer or not v_fixed_search_path then
        raise exception 'SECURITY DEFINER or empty search_path contract failed for %', v_function::regprocedure;
    end if;
    if v_public_execute then
        raise exception 'PUBLIC must not execute %', v_function::regprocedure;
    end if;
    if has_function_privilege('anon', v_function, 'EXECUTE')
       or has_function_privilege('authenticated', v_function, 'EXECUTE')
       or not has_function_privilege('service_role', v_function, 'EXECUTE') then
        raise exception 'Effective role grants are incorrect for %', v_function::regprocedure;
    end if;
end;
$security$;

do $$
declare
    v_org uuid := gen_random_uuid();
    v_user uuid := gen_random_uuid();
    v_run uuid := gen_random_uuid();
    v_approval_run uuid := gen_random_uuid();
    v_stale_version_run uuid := gen_random_uuid();
    v_request uuid := gen_random_uuid();
    v_approval_request uuid := gen_random_uuid();
    v_stale_version_request uuid := gen_random_uuid();
    v_claim jsonb;
    v_suspend boolean;
    v_resume jsonb;
    v_replay jsonb;
    v_approval_resume jsonb;
    v_stale_version_resume jsonb;
    v_stale_claim jsonb;
    v_old_token uuid;
    v_stale_status text;
    v_stale_expiry timestamptz;
    v_new_token uuid;
    v_status text;
    v_checkpoint_version integer;
    v_checkpoint_state text;
    v_expiry timestamptz;
    v_snapshot jsonb;
    v_audit_count integer;
begin
    insert into auth.users (id) values (v_user);
    insert into public.organizations (id, created_by) values (v_org, v_user);
    insert into public.organization_members (organization_id, user_id, role, status)
    values (v_org, v_user, 'owner', 'active');

    insert into public.agent_runs (id, organization_id, user_id, request_id, status)
    values
        (v_run, v_org, v_user, v_request::text, 'queued'),
        (v_approval_run, v_org, v_user, v_approval_request::text, 'queued'),
        (v_stale_version_run, v_org, v_user, v_stale_version_request::text, 'queued');

    v_claim := public.claim_agent_run(v_org, v_run, 'worker-resume', 60);
    if v_claim->>'outcome' <> 'acquired' then
        raise exception 'Could not acquire resumable run';
    end if;
    v_old_token := (v_claim->>'lease_token')::uuid;

    v_suspend := public.suspend_agent_run(
        v_org, v_run, v_user, v_request, 'worker-resume', v_old_token,
        'waiting_for_user', 1,
        jsonb_build_object(
            'run_id', v_run,
            'organization_id', v_org,
            'actor_id', v_user,
            'request_id', v_request,
            'state', 'waiting_for_user',
            'version', 7,
            'checkpoint_version', 1
        )
    );
    if not v_suspend then
        raise exception 'Could not suspend resumable run';
    end if;

    v_resume := public.resume_agent_run(
        v_org, v_run, v_user, v_request, 'worker-resume', 60,
        1, 7, 'resume-idempotency-001'
    );
    if v_resume->>'outcome' <> 'acquired' or v_resume->>'replayed' <> 'false' then
        raise exception 'Valid owner could not resume waiting run';
    end if;
    begin
        perform public.resume_agent_run(
            v_org, v_run, v_user, v_request, 'worker-resume', 60,
            1, 2147483647, 'resume-overflow-version'
        );
        raise exception 'Out-of-range resume snapshot version was accepted';
    exception
        when sqlstate '22023' then null;
    end;

    v_new_token := (v_resume->>'lease_token')::uuid;
    if v_new_token = v_old_token then
        raise exception 'Resume did not issue a fresh fencing token';
    end if;

    select status into v_status
      from public.agent_runs
     where organization_id = v_org and id = v_run;
    select snapshot, state into v_snapshot, v_checkpoint_state
      from public.agent_run_checkpoints
     where organization_id = v_org and run_id = v_run;
    if v_status <> 'running' or v_checkpoint_state <> 'running'
       or v_snapshot->>'state' <> 'running'
       or v_snapshot->>'version' <> '8'
       or v_snapshot->>'checkpoint_version' <> '1' then
        raise exception 'Resume did not atomically restore running state and snapshot version';
    end if;

    v_replay := public.resume_agent_run(
        v_org, v_run, v_user, v_request, 'worker-resume', 60,
        1, 7, 'resume-idempotency-001'
    );
    if v_replay->>'outcome' <> 'acquired'
       or v_replay->>'replayed' <> 'true'
       or (v_replay->>'lease_token')::uuid <> v_new_token then
        raise exception 'Idempotent resume replay did not return the existing active fence';
    end if;

    v_replay := public.resume_agent_run(
        v_org, v_run, v_user, v_request, 'worker-resume', 90,
        1, 7, 'resume-idempotency-001'
    );
    if v_replay->>'outcome' <> 'lost' then
        raise exception 'Resume idempotency key accepted a changed lease duration';
    end if;

    update public.organization_members
       set status = 'suspended'
     where organization_id = v_org and user_id = v_user;
    v_replay := public.resume_agent_run(
        v_org, v_run, v_user, v_request, 'worker-resume', 60,
        1, 7, 'resume-idempotency-001'
    );
    if v_replay->>'outcome' <> 'lost' then
        raise exception 'Resume replay succeeded after actor membership was suspended';
    end if;
    update public.organization_members
       set status = 'active'
     where organization_id = v_org and user_id = v_user;

    v_resume := public.resume_agent_run(
        v_org, v_run, v_user, v_request, 'worker-resume', 60,
        1, 6, 'resume-idempotency-001'
    );
    if v_resume->>'outcome' <> 'lost' then
        raise exception 'Reused idempotency key with changed snapshot version was not rejected';
    end if;

    select count(*) into v_audit_count
      from public.audit_events
     where organization_id = v_org
       and actor_user_id = v_user
       and event_type = 'agent_run.resumed'
       and target_id = v_run::text;
    if v_audit_count <> 1 then
        raise exception 'Resume must append exactly one audit event despite idempotent replay';
    end if;

    v_stale_claim := public.claim_agent_run(v_org, v_stale_version_run, 'worker-resume', 60);
    if v_stale_claim->>'outcome' <> 'acquired' then
        raise exception 'Could not acquire stale-version test run';
    end if;
    v_suspend := public.suspend_agent_run(
        v_org, v_stale_version_run, v_user, v_stale_version_request,
        'worker-resume', (v_stale_claim->>'lease_token')::uuid,
        'waiting_for_user', 1,
        jsonb_build_object(
            'run_id', v_stale_version_run,
            'organization_id', v_org,
            'actor_id', v_user,
            'request_id', v_stale_version_request,
            'state', 'waiting_for_user',
            'version', 5,
            'checkpoint_version', 1
        )
    );
    if not v_suspend then
        raise exception 'Could not suspend stale-version test run';
    end if;
    v_stale_version_resume := public.resume_agent_run(
        v_org, v_stale_version_run, v_user, v_stale_version_request,
        'worker-resume', 60, 1, 4, 'stale-snapshot-version'
    );
    if v_stale_version_resume->>'outcome' <> 'not_claimable' then
        raise exception 'Stale snapshot version was accepted for resume';
    end if;
    select status into v_stale_status
      from public.agent_runs
     where organization_id = v_org and id = v_stale_version_run;
    select expires_at into v_stale_expiry
      from public.agent_run_leases
     where organization_id = v_org and run_id = v_stale_version_run;
    if v_stale_status <> 'waiting_for_user' or v_stale_expiry > now() then
        raise exception 'Rejected stale-version resume mutated run or lease';
    end if;

    v_stale_version_resume := public.resume_agent_run(
        v_org, v_stale_version_run, gen_random_uuid(), v_stale_version_request,
        'worker-resume', 60, 1, 5, 'foreign-actor-stale-run'
    );
    if v_stale_version_resume->>'outcome' <> 'not_claimable' then
        raise exception 'Foreign actor resumed another member run';
    end if;

    v_claim := public.claim_agent_run(v_org, v_approval_run, 'worker-resume', 60);
    if v_claim->>'outcome' <> 'acquired' then
        raise exception 'Could not acquire approval-waiting test run';
    end if;
    v_suspend := public.suspend_agent_run(
        v_org, v_approval_run, v_user, v_approval_request, 'worker-resume',
        (v_claim->>'lease_token')::uuid, 'waiting_for_approval', 1,
        jsonb_build_object(
            'run_id', v_approval_run,
            'organization_id', v_org,
            'actor_id', v_user,
            'request_id', v_approval_request,
            'state', 'waiting_for_approval',
            'version', 1,
            'checkpoint_version', 1
        )
    );
    if not v_suspend then
        raise exception 'Could not suspend approval-waiting test run';
    end if;
    v_approval_resume := public.resume_agent_run(
        v_org, v_approval_run, v_user, v_approval_request, 'worker-resume',
        60, 1, 1, 'approval-must-not-generic-resume'
    );
    if v_approval_resume->>'outcome' <> 'not_claimable' then
        raise exception 'Approval wait bypassed the dedicated approval gate';
    end if;

    v_resume := public.resume_agent_run(
        v_org, v_run, gen_random_uuid(), v_request, 'worker-resume',
        60, 1, 7, 'resume-idempotency-001'
    );
    if v_resume->>'outcome' <> 'lost' then
        raise exception 'Foreign actor reused another actor resume idempotency key';
    end if;

    v_suspend := public.suspend_agent_run(
        v_org, v_run, v_user, v_request, 'worker-resume', v_new_token,
        'paused', 2,
        jsonb_build_object(
            'run_id', v_run,
            'organization_id', v_org,
            'actor_id', v_user,
            'request_id', v_request,
            'state', 'paused',
            'version', 8,
            'checkpoint_version', 2
        )
    );
    if v_suspend then
        raise exception 'Suspension accepted a non-advancing Harness snapshot version';
    end if;
    select status into v_status
      from public.agent_runs
     where organization_id = v_org and id = v_run;
    select expires_at into v_expiry
      from public.agent_run_leases
     where organization_id = v_org and run_id = v_run;
    if v_status <> 'running' or v_expiry <= now() then
        raise exception 'Rejected stale Harness snapshot changed run or lease';
    end if;

    v_suspend := public.suspend_agent_run(
        v_org, v_run, v_user, v_request, 'worker-resume', v_new_token,
        'paused', 2,
        jsonb_build_object(
            'run_id', v_run,
            'organization_id', v_org,
            'actor_id', v_user,
            'request_id', v_request,
            'state', 'paused',
            'version', 9,
            'checkpoint_version', 2
        )
    );
    if not v_suspend then
        raise exception 'Suspension rejected a strictly advancing Harness snapshot version';
    end if;
    select status into v_status
      from public.agent_runs
     where organization_id = v_org and id = v_run;
    select checkpoint_version into v_checkpoint_version
      from public.agent_run_checkpoints
     where organization_id = v_org and run_id = v_run;
    select expires_at into v_expiry
      from public.agent_run_leases
     where organization_id = v_org and run_id = v_run;
    if v_status <> 'paused' or v_checkpoint_version <> 2 or v_expiry > now() then
        raise exception 'Second suspension did not advance checkpoint and release lease';
    end if;
end;
$$;

rollback;
