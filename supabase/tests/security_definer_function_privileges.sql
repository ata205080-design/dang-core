begin;

-- Catalog-level audit for the complete disposable migration chain.
-- This verifies effective anon/PUBLIC access, migration ownership and fixed
-- function search_path settings for every application SECURITY DEFINER routine.
do $security_definer_audit$
declare
    v_function record;
    v_search_path text;
    v_public_execute boolean;
    v_count integer := 0;
    v_expected_owner oid;
begin
    select oid into v_expected_owner from pg_roles where rolname = current_user;

    for v_function in
        select p.oid, n.nspname, p.proname,
               pg_get_function_identity_arguments(p.oid) as identity_arguments,
               p.proowner, p.proconfig, p.proacl
          from pg_proc p
          join pg_namespace n on n.oid = p.pronamespace
         where n.nspname in ('public', 'private')
           and p.prosecdef
         order by n.nspname, p.proname, pg_get_function_identity_arguments(p.oid)
    loop
        v_count := v_count + 1;

        if v_function.proowner <> v_expected_owner then
            raise exception 'SECURITY DEFINER owner mismatch: %.%(%)',
                v_function.nspname, v_function.proname, v_function.identity_arguments;
        end if;

        select replace(replace(split_part(setting, '=', 2), '"', ''), ' ', '')
          into v_search_path
          from unnest(coalesce(v_function.proconfig, array[]::text[])) as config(setting)
         where config.setting like 'search_path=%'
         limit 1;

        if v_search_path is null then
            raise exception 'SECURITY DEFINER function lacks fixed search_path: %.%(%)',
                v_function.nspname, v_function.proname, v_function.identity_arguments;
        end if;
        if position('$user' in v_search_path) > 0
           or position('pg_temp' in v_search_path) > 0 then
            raise exception 'SECURITY DEFINER function has dynamic/temporary search_path: %.%(%)',
                v_function.nspname, v_function.proname, v_function.identity_arguments;
        end if;

        if has_function_privilege('anon', v_function.oid, 'EXECUTE') then
            raise exception 'anon has effective EXECUTE on SECURITY DEFINER function: %.%(%)',
                v_function.nspname, v_function.proname, v_function.identity_arguments;
        end if;

        select exists (
            select 1
              from aclexplode(coalesce(
                  v_function.proacl,
                  acldefault('f', v_function.proowner)
              )) acl
             where acl.grantee = 0
               and acl.privilege_type = 'EXECUTE'
        ) into v_public_execute;

        if v_public_execute then
            raise exception 'PUBLIC has EXECUTE on SECURITY DEFINER function: %.%(%)',
                v_function.nspname, v_function.proname, v_function.identity_arguments;
        end if;

        raise notice 'FUNCTION_ACL: %.%(%) authenticated=% service_role=%',
            v_function.nspname,
            v_function.proname,
            v_function.identity_arguments,
            has_function_privilege('authenticated', v_function.oid, 'EXECUTE'),
            has_function_privilege('service_role', v_function.oid, 'EXECUTE');
    end loop;

    if v_count = 0 then
        raise exception 'No application SECURITY DEFINER functions were found to audit';
    end if;

    raise notice 'Verified % application SECURITY DEFINER functions: owner, search_path, anon and PUBLIC ACLs.',
        v_count;
end;
$security_definer_audit$;

-- Pin the intended effective grants for the highest-risk trusted RPCs.
-- These are deliberately checked after the complete disposable migration sequence.
do $trusted_rpc_acl$
declare
    v_expected record;
    v_function_oid oid;
    v_service_role_execute boolean;
    v_authenticated_execute boolean;
begin
    for v_expected in
        select *
          from (values
            ('public.record_billing_usage(uuid, text, text, numeric, text, text, text, jsonb)', true, false),
            ('public.apply_google_play_rtdn(text, text, text, text, timestamptz, boolean, text, timestamptz)', true, false),
            ('public.inventory_account_deletion_resource(uuid, text)', true, false),
            ('public.mutate_account_deletion_resource(uuid, text, integer, text)', false, false),
            ('public.verify_account_deletion_resource(uuid, text)', true, false),
            ('public.mutate_account_deletion_resource_fenced(uuid, uuid, uuid, text, integer, text)', true, false),
            ('public.resolve_google_play_subscription_binding(text, text)', true, false)
          ) as expected(signature, service_role_execute, authenticated_execute)
    loop
        v_function_oid := to_regprocedure(v_expected.signature);
        if v_function_oid is null then
            raise exception 'Expected trusted RPC is missing: %', v_expected.signature;
        end if;

        v_service_role_execute := has_function_privilege(
            'service_role', v_function_oid, 'EXECUTE'
        );
        v_authenticated_execute := has_function_privilege(
            'authenticated', v_function_oid, 'EXECUTE'
        );

        if v_service_role_execute is distinct from v_expected.service_role_execute then
            raise exception 'Unexpected service_role EXECUTE on %: expected %, got %',
                v_expected.signature, v_expected.service_role_execute, v_service_role_execute;
        end if;
        if v_authenticated_execute is distinct from v_expected.authenticated_execute then
            raise exception 'Unexpected authenticated EXECUTE on %: expected %, got %',
                v_expected.signature, v_expected.authenticated_execute, v_authenticated_execute;
        end if;
    end loop;

    raise notice 'Verified effective service_role/authenticated grants for 7 trusted RPC contracts.';
end;
$trusted_rpc_acl$;

rollback;
