\set ON_ERROR_STOP on
begin;

do $$
declare
    v_org uuid := gen_random_uuid();
    v_actor uuid := gen_random_uuid();
    v_second_actor uuid := gen_random_uuid();
    v_non_member uuid := gen_random_uuid();
    v_request uuid := gen_random_uuid();
    v_fingerprint text := 'sha256:v1:' || repeat('a', 64);
    v_replay jsonb;
    v_result jsonb;
begin
    insert into auth.users (id) values (v_actor), (v_second_actor), (v_non_member);
    insert into public.organizations (id, created_by) values (v_org, v_actor);
    insert into public.organization_members (organization_id, user_id, role, status)
    values
        (v_org, v_actor, 'operator', 'active'),
        (v_org, v_second_actor, 'manager', 'active');

    v_result := public.create_or_get_agent_run(v_org, v_actor, v_request, v_fingerprint);
    if v_result->>'outcome' <> 'created' or v_result->>'status' <> 'queued' then
        raise exception 'Expected first durable run creation, got %', v_result;
    end if;

    v_replay := public.create_or_get_agent_run(v_org, v_actor, v_request, v_fingerprint);
    if v_replay->>'outcome' <> 'replayed'
       or (v_replay->>'run_id') <> (v_result->>'run_id') then
        raise exception 'Expected replay to return the original run, got %', v_replay;
    end if;

    v_result := public.create_or_get_agent_run(
        v_org, v_actor, v_request, 'sha256:v1:' || repeat('b', 64)
    );
    if v_result->>'outcome' <> 'conflict' then
        raise exception 'Changed request fingerprint must conflict, got %', v_result;
    end if;

    v_result := public.create_or_get_agent_run(v_org, v_second_actor, v_request, v_fingerprint);
    if v_result->>'outcome' <> 'conflict' then
        raise exception 'A different active actor must not replay another actor run, got %', v_result;
    end if;

    begin
        perform public.create_or_get_agent_run(v_org, v_actor, gen_random_uuid(), null);
        raise exception 'A null request fingerprint must be rejected';
    exception when sqlstate '22023' then
        null;
    end;

    if has_function_privilege(
        'anon', 'public.create_or_get_agent_run(uuid,uuid,uuid,text)', 'EXECUTE'
    ) or has_function_privilege(
        'authenticated', 'public.create_or_get_agent_run(uuid,uuid,uuid,text)', 'EXECUTE'
    ) then
        raise exception 'Client roles must not execute the durable run RPC';
    end if;

    if not has_function_privilege(
        'service_role', 'public.create_or_get_agent_run(uuid,uuid,uuid,text)', 'EXECUTE'
    ) then
        raise exception 'The trusted service role must execute the durable run RPC';
    end if;

    v_result := public.create_or_get_agent_run(
        v_org, v_non_member, gen_random_uuid(), v_fingerprint
    );
    if v_result->>'outcome' <> 'forbidden' then
        raise exception 'A non-member must be rejected, got %', v_result;
    end if;
end;
$$;

rollback;
