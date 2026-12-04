\set ON_ERROR_STOP on
begin;

do $security$
declare
    v_function oid := 'public.suspend_agent_run(uuid,uuid,uuid,uuid,text,uuid,text,integer,jsonb)'::regprocedure;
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
    v_stale_run uuid := gen_random_uuid();
    v_version_gap_run uuid := gen_random_uuid();
    v_request uuid := gen_random_uuid();
    v_stale_request uuid := gen_random_uuid();
    v_gap_request uuid := gen_random_uuid();
    v_lease jsonb;
    v_stale_lease jsonb;
    v_gap_lease jsonb;
    v_token uuid;
    v_status text;
    v_checkpoint_version integer;
    v_expiry timestamptz;
    v_snapshot jsonb;
    v_suspended boolean;
    v_reclaim jsonb;
begin
    insert into auth.users (id) values (v_user);
    insert into public.organizations (id, created_by) values (v_org, v_user);
    insert into public.organization_members (organization_id, user_id, role, status)
    values (v_org, v_user, 'owner', 'active');

    insert into public.agent_runs (id, organization_id, user_id, request_id, status)
    values
        (v_run, v_org, v_user, v_request::text, 'queued'),
        (v_stale_run, v_org, v_user, v_stale_request::text, 'queued'),
        (v_version_gap_run, v_org, v_user, v_gap_request::text, 'queued');

    v_lease := public.claim_agent_run(v_org, v_run, 'worker-suspend', 60);
    if v_lease->>'outcome' <> 'acquired' then
        raise exception 'Could not acquire primary run lease';
    end if;
    v_token := (v_lease->>'lease_token')::uuid;

    begin
        perform public.suspend_agent_run(
            v_org, v_run, v_user, v_request, 'worker-suspend', v_token,
            'waiting_for_user', 1,
            jsonb_build_object(
                'run_id', v_run,
                'organization_id', v_org,
                'actor_id', v_user,
                'request_id', v_request,
                'state', 'waiting_for_user',
                'version', '2147483648',
                'checkpoint_version', 1
            )
        );
        raise exception 'Out-of-range snapshot version was accepted';
    exception
        when sqlstate '22023' then null;
    end;

    v_snapshot := jsonb_build_object(
        'run_id', v_run,
        'organization_id', v_org,
        'actor_id', v_user,
        'request_id', v_request,
        'state', 'waiting_for_user',
        'version', 1,
        'checkpoint_version', 1,
        'checkpoint', jsonb_build_object('question', 'Confirm inventory adjustment')
    );

    v_suspended := public.suspend_agent_run(
        v_org, v_run, v_user, v_request, 'worker-suspend', v_token,
        'waiting_for_user', 1, v_snapshot
    );
    if not v_suspended then
        raise exception 'Current lease owner could not suspend the run';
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

    if v_status <> 'waiting_for_user'
       or v_checkpoint_version <> 1
       or v_expiry > now() then
        raise exception 'Suspension did not atomically persist checkpoint, waiting status, and lease release';
    end if;

    v_reclaim := public.claim_agent_run(v_org, v_run, 'worker-replay', 60);
    if v_reclaim->>'outcome' <> 'not_claimable' then
        raise exception 'Suspended run was claimable without an explicit resume transition';
    end if;

    v_stale_lease := public.claim_agent_run(v_org, v_stale_run, 'worker-suspend', 60);
    if v_stale_lease->>'outcome' <> 'acquired' then
        raise exception 'Could not acquire stale-token test lease';
    end if;
    v_snapshot := jsonb_build_object(
        'run_id', v_stale_run,
        'organization_id', v_org,
        'actor_id', v_user,
        'request_id', v_stale_request,
        'state', 'paused',
        'version', 1,
        'checkpoint_version', 1
    );
    v_suspended := public.suspend_agent_run(
        v_org, v_stale_run, v_user, v_stale_request, 'worker-suspend',
        gen_random_uuid(), 'paused', 1, v_snapshot
    );
    if v_suspended then
        raise exception 'Foreign fencing token suspended the run';
    end if;
    select status into v_status
      from public.agent_runs
     where organization_id = v_org and id = v_stale_run;
    select expires_at into v_expiry
      from public.agent_run_leases
     where organization_id = v_org and run_id = v_stale_run;
    if v_status <> 'running' or v_expiry <= now()
       or exists (
            select 1 from public.agent_run_checkpoints
             where organization_id = v_org and run_id = v_stale_run
       ) then
        raise exception 'Rejected stale-token suspension changed durable state';
    end if;

    v_gap_lease := public.claim_agent_run(v_org, v_version_gap_run, 'worker-suspend', 60);
    if v_gap_lease->>'outcome' <> 'acquired' then
        raise exception 'Could not acquire checkpoint-version test lease';
    end if;
    v_snapshot := jsonb_build_object(
        'run_id', v_version_gap_run,
        'organization_id', v_org,
        'actor_id', v_user,
        'request_id', v_gap_request,
        'state', 'paused',
        'version', 1,
        'checkpoint_version', 2
    );
    v_suspended := public.suspend_agent_run(
        v_org, v_version_gap_run, v_user, v_gap_request, 'worker-suspend',
        (v_gap_lease->>'lease_token')::uuid, 'paused', 2, v_snapshot
    );
    if v_suspended then
        raise exception 'Checkpoint version gap was accepted';
    end if;
    select status into v_status
      from public.agent_runs
     where organization_id = v_org and id = v_version_gap_run;
    select expires_at into v_expiry
      from public.agent_run_leases
     where organization_id = v_org and run_id = v_version_gap_run;
    if v_status <> 'running' or v_expiry <= now() then
        raise exception 'Rejected checkpoint version gap changed run or lease state';
    end if;
end;
$$;

rollback;
