begin;

-- Verify the RPC contract used by the API includes cancellation state in both
-- the argument list and returned row. Full behavior is covered by the existing
-- Google Play lifecycle SQL test after this migration is applied.
do $privileges$
declare
    v_subscription oid := 'public.apply_google_play_subscription(uuid,text,text,text,text,timestamp with time zone,boolean,text,text)'::regprocedure;
    v_helper oid := 'private.can_manage_org_billing(uuid)'::regprocedure;
    v_public_execute boolean;
begin
    if to_regprocedure(
        'public.apply_google_play_subscription(uuid,text,text,text,text,timestamp with time zone,boolean,text)'
    ) is not null then
        raise exception 'Legacy 8-argument Google Play entitlement RPC must be removed';
    end if;

    if has_function_privilege('authenticated', v_subscription, 'EXECUTE')
       or has_function_privilege('anon', v_subscription, 'EXECUTE')
       or not has_function_privilege('service_role', v_subscription, 'EXECUTE') then
        raise exception 'Google Play subscription RPC must be service_role-only';
    end if;
    select exists (
        select 1 from aclexplode(coalesce(
            (select proacl from pg_proc where oid = v_subscription),
            acldefault('f', (select proowner from pg_proc where oid = v_subscription))
        )) acl
        where acl.grantee = 0 and acl.privilege_type = 'EXECUTE'
    ) into v_public_execute;
    if v_public_execute then
        raise exception 'PUBLIC must not execute Google Play subscription RPC';
    end if;

    if has_function_privilege('authenticated', v_helper, 'EXECUTE')
       or has_function_privilege('anon', v_helper, 'EXECUTE')
       or has_function_privilege('service_role', v_helper, 'EXECUTE') then
        raise exception 'Internal billing helper must not be directly executable by API roles';
    end if;
end;
$privileges$;

do $test$
declare
    v_signature regprocedure;
    v_definition text;
begin
    v_signature := to_regprocedure(
        'public.apply_google_play_subscription(uuid,text,text,text,text,timestamp with time zone,boolean,text,text)'
    );
    if v_signature is null then
        raise exception 'Google Play subscription RPC with cancellation argument is missing';
    end if;

    select pg_get_function_result(v_signature) into v_definition;
    if position('cancel_at_period_end boolean' in v_definition) = 0 then
        raise exception 'Google Play subscription RPC does not return cancellation state';
    end if;
end;
$test$;

rollback;
