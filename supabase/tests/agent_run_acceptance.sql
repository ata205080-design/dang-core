begin;

do $$
declare
    v_org uuid := gen_random_uuid();
    v_actor uuid := gen_random_uuid();
    v_other_actor uuid := gen_random_uuid();
    v_request uuid := gen_random_uuid();
    v_other_request uuid := gen_random_uuid();
    v_run_id uuid;
    v_result jsonb;
    v_conflict jsonb;
    v_actor_conflict jsonb;
begin
    insert into auth.users(id) values (v_actor), (v_other_actor);
    insert into public.organizations(id, name, slug, created_by)
    values (
        v_org,
        'Harness Acceptance Test',
        'harness-' || substr(replace(v_org::text, '-', ''), 1, 12),
        v_actor
    );
    insert into public.organization_members(organization_id, user_id, role, status)
    values
        (v_org, v_actor, 'operator', 'active'),
        (v_org, v_other_actor, 'operator', 'active');

    if has_function_privilege(
        'authenticated',
        'public.create_or_get_agent_run(uuid, uuid, uuid, smallint, text)',
        'execute'
    ) then
        raise exception 'authenticated role must not execute durable run acceptance';
    end if;
    if not has_function_privilege(
        'service_role',
        'public.create_or_get_agent_run(uuid, uuid, uuid, smallint, text)',
        'execute'
    ) then
        raise exception 'service_role must execute durable run acceptance';
    end if;

    v_result := public.create_or_get_agent_run(
        v_org, v_actor, v_request, 1::smallint, repeat('a', 64)
    );
    if v_result->>'outcome' <> 'created' or v_result->>'status' <> 'queued' then
        raise exception 'first durable run request was not created: %', v_result;
    end if;
    v_run_id := (v_result->>'run_id')::uuid;

    v_result := public.create_or_get_agent_run(
        v_org, v_actor, v_request, 1::smallint, repeat('a', 64)
    );
    if v_result->>'outcome' <> 'replayed'
       or (v_result->>'run_id')::uuid <> v_run_id then
        raise exception 'same actor and fingerprint did not replay the same run: %', v_result;
    end if;

    v_conflict := public.create_or_get_agent_run(
        v_org, v_actor, v_request, 1::smallint, repeat('b', 64)
    );
    if v_conflict->>'outcome' <> 'conflict'
       or v_conflict ? 'run_id' then
        raise exception 'changed fingerprint was not rejected without run identity: %', v_conflict;
    end if;

    v_actor_conflict := public.create_or_get_agent_run(
        v_org, v_other_actor, v_request, 1::smallint, repeat('a', 64)
    );
    if v_actor_conflict->>'outcome' <> 'actor_conflict'
       or v_actor_conflict ? 'run_id' then
        raise exception 'cross-actor replay was not rejected: %', v_actor_conflict;
    end if;

    update public.organization_members
       set status = 'suspended'
     where organization_id = v_org and user_id = v_actor;
    begin
        perform public.create_or_get_agent_run(
            v_org, v_actor, v_other_request, 1::smallint, repeat('c', 64)
        );
        raise exception 'suspended actor was unexpectedly accepted';
    exception when insufficient_privilege then
        null;
    end;

    begin
        insert into public.agent_runs (
            organization_id, user_id, request_id, request_fingerprint_version
        ) values (v_org, v_other_actor, gen_random_uuid()::text, 1::smallint);
        raise exception 'partial fingerprint pair was unexpectedly accepted';
    exception when check_violation then
        null;
    end;
end;
$$;

rollback;
