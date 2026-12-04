begin;

do $test$
declare
    v_org uuid := 'a1000000-0000-4000-8000-000000000001';
    v_admin uuid := 'a2000000-0000-4000-8000-000000000001';
    v_uid text := 'firebase-test-user-001';
    v_role text;
    v_count integer;
begin
    insert into auth.users(id) values (v_admin) on conflict do nothing;
    insert into public.organizations(id, created_by)
    values (v_org, v_admin)
    on conflict (id) do nothing;

    insert into public.organization_members (
        organization_id, user_id, role, status
    ) values (
        v_org, v_admin, 'admin', 'active'
    )
    on conflict (organization_id, user_id) do nothing;

    insert into public.firebase_users (firebase_uid)
    values (v_uid)
    on conflict (firebase_uid) do nothing;
    perform pg_catalog.set_config('request.jwt.claim.role', 'service_role', true);

    -- A verified UID may be registered without creating a Supabase Auth user.
    select count(*) into v_count
      from public.resolve_firebase_chat_membership(v_uid, v_org);
    if v_count <> 0 then
        raise exception 'A Firebase identity without membership was authorized';
    end if;
    insert into public.organization_members (
        organization_id, user_id, firebase_uid, role, status
    ) values (
        v_org, null, v_uid, 'operator', 'active'
    );

    select role into v_role
      from public.resolve_firebase_chat_membership(v_uid, v_org);
    if v_role is distinct from 'operator' then
        raise exception 'Active Firebase membership did not resolve its database role';
    end if;

    if not private.is_firebase_org_member(v_uid, v_org) then
        raise exception 'Active Firebase membership helper rejected a valid member';
    end if;
    if not private.has_firebase_org_role(v_uid, v_org, array['owner','admin','manager','operator']) then
        raise exception 'Firebase role helper rejected an allowed role';
    end if;
    if private.has_firebase_org_role(v_uid, v_org, array['owner','admin']) then
        raise exception 'Firebase role helper granted an unassigned role';
    end if;
    if exists (
        select 1
        from public.resolve_firebase_chat_membership(
            v_uid,
            'a1000000-0000-4000-8000-000000000099'::uuid
        )
    ) then
        raise exception 'Firebase membership crossed organization boundary';
    end if;

    update public.organization_members
       set status = 'suspended'
     where organization_id = v_org
       and firebase_uid = v_uid;
    if private.is_firebase_org_member(v_uid, v_org) then
        raise exception 'Suspended Firebase membership remained active';
    end if;
    if exists (select 1 from public.resolve_firebase_chat_membership(v_uid, v_org)) then
        raise exception 'Suspended Firebase membership was returned by resolver';
    end if;

    update public.organization_members
       set status = 'active'
     where organization_id = v_org
       and firebase_uid = v_uid;

    begin
        perform * from public.resolve_firebase_chat_membership(' bad uid ', v_org);
        raise exception 'Invalid Firebase UID input was accepted';
    exception
        when sqlstate '22023' then null;
    end;

    if has_table_privilege('anon', 'public.firebase_users', 'SELECT')
       or has_table_privilege('authenticated', 'public.firebase_users', 'SELECT')
       or has_table_privilege('service_role', 'public.firebase_users', 'SELECT') then
        raise exception 'Firebase identity anchor has direct table grants';
    end if;

    if has_function_privilege(
        'anon',
        'public.resolve_firebase_chat_membership(text,uuid)',
        'EXECUTE'
    ) or has_function_privilege(
        'authenticated',
        'public.resolve_firebase_chat_membership(text,uuid)',
        'EXECUTE'
    ) then
        raise exception 'Untrusted database roles can execute Firebase membership resolver';
    end if;
    if not has_function_privilege(
        'service_role',
        'public.resolve_firebase_chat_membership(text,uuid)',
        'EXECUTE'
    ) then
        raise exception 'service_role cannot execute Firebase membership resolver';
    end if;
end;
$test$;

-- Authenticated admins must not be able to create or mutate Firebase bindings.
set local role authenticated;
select set_config(
    'request.jwt.claim.sub',
    'a2000000-0000-4000-8000-000000000001',
    true
);

do $rls$
declare
    v_org uuid := 'a1000000-0000-4000-8000-000000000001';
    v_uid text := 'firebase-test-user-001';
begin
    begin
        insert into public.organization_members (
            organization_id, user_id, firebase_uid, role, status
        ) values (
            v_org, null, v_uid, 'operator', 'active'
        );
        raise exception 'Authenticated role inserted a Firebase UID binding';
    exception
        when insufficient_privilege then null;
    end;

    update public.organization_members
       set status = 'suspended'
     where organization_id = v_org
       and firebase_uid = v_uid;

    if not exists (
        select 1
        from public.organization_members
        where organization_id = v_org
          and firebase_uid = v_uid
          and status = 'active'
    ) then
        raise exception 'Authenticated role mutated a Firebase membership';
    end if;
end;
$rls$;

reset role;
rollback;
