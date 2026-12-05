begin;

do $apple_storekit_contract$
declare
    v_function oid;
    v_provider_check text;
begin
    if not exists (
        select 1
          from information_schema.columns
         where table_schema = 'public'
           and table_name = 'billing_plans'
           and column_name = 'apple_product_id'
           and data_type = 'text'
    ) then
        raise exception 'billing_plans.apple_product_id is missing';
    end if;

    select pg_get_constraintdef(c.oid)
      into v_provider_check
      from pg_constraint c
     where c.conrelid = 'public.organization_subscriptions'::regclass
       and c.conname = 'organization_subscriptions_provider_check';

    if v_provider_check is null or position('apple_iap' in v_provider_check) = 0 then
        raise exception 'organization_subscriptions provider constraint does not include apple_iap';
    end if;

    v_function := to_regprocedure(
        'public.apply_apple_subscription(uuid,text,text,text,text,timestamp with time zone,boolean,text)'
    );
    if v_function is null then
        raise exception 'apply_apple_subscription RPC is missing';
    end if;
    if not has_function_privilege('authenticated', v_function, 'EXECUTE') then
        raise exception 'authenticated role cannot execute apply_apple_subscription';
    end if;
    if has_function_privilege('anon', v_function, 'EXECUTE') then
        raise exception 'anon role can execute apply_apple_subscription';
    end if;
    if exists (
        select 1
          from pg_proc p,
               lateral aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) acl
         where p.oid = v_function
           and acl.grantee = 0
           and acl.privilege_type = 'EXECUTE'
    ) then
        raise exception 'PUBLIC can execute apply_apple_subscription';
    end if;
end;
$apple_storekit_contract$;

rollback;
