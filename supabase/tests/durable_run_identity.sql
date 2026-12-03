\set ON_ERROR_STOP on
begin;

do $$
declare
    v_org uuid := gen_random_uuid();
    v_actor uuid := gen_random_uuid();
    v_second_actor uuid := gen_random_uuid();
    v_non_member uuid := gen_random_uuid();
    v_request uuid := gen_random_uuid();
    v_fingerprint text := 'sha256:v2:' || repeat('a', 64);
    v_replay jsonb;
    v_result jsonb;
    v_function oid;
    v_owner_matches boolean;
    v_is_definer boolean;
    v_fixed_search_path boolean;
    v_public_execute boolean;
begin
    -- Verify effective ACLs and SECURITY DEFINER ownership on the disposable
    -- PostgreSQL replay, not merely the presence of GRANT/REVOKE statements.
    foreach v_function in array array[
        'public.create_or_get_agent_run(uuid,uuid,uuid,text)'::regprocedure,
        'public.suspend_agent_run(uuid,uuid,uuid,uuid,text,uuid,text,integer,jsonb)'::regprocedure,
        'public.resume_agent_run(uuid,uuid,uuid,uuid,text,integer,integer,integer,text)'::regprocedure
    ] loop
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
    end loop;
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
        v_org, v_actor, v_request, 'sha256:v2:' || repeat('b', 64)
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
