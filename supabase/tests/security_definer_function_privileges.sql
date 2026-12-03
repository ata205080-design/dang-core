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
    end loop;

    if v_count = 0 then
        raise exception 'No application SECURITY DEFINER functions were found to audit';
    end if;

    raise notice 'Verified % application SECURITY DEFINER functions: owner, search_path, anon and PUBLIC ACLs.',
        v_count;
end;
$security_definer_audit$;

rollback;
