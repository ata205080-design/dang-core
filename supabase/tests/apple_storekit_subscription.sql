begin;

insert into public.organizations (id)
values
    ('66666666-6666-4666-8666-666666666666'),
    ('77777777-7777-4777-8777-777777777777');

insert into auth.users (id)
values
    ('dddddddd-dddd-4ddd-8ddd-dddddddddddd'),
    ('eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee')
on conflict (id) do nothing;

create table if not exists public.organization_members (
    organization_id uuid not null,
    user_id uuid not null,
    role text not null,
    status text not null,
    primary key (organization_id, user_id)
);

insert into public.organization_members (organization_id, user_id, role, status)
values
    ('66666666-6666-4666-8666-666666666666',
     'dddddddd-dddd-4ddd-8ddd-dddddddddddd', 'owner', 'active'),
    ('77777777-7777-4777-8777-777777777777',
     'dddddddd-dddd-4ddd-8ddd-dddddddddddd', 'admin', 'active'),
    ('66666666-6666-4666-8666-666666666666',
     'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee', 'manager', 'active')
on conflict (organization_id, user_id) do update
set role = excluded.role, status = excluded.status;

insert into public.billing_plans (
    code, name, currency, interval, price_minor, is_active, apple_product_id
)
values (
    'apple-storekit-lifecycle-test',
    'Apple StoreKit Lifecycle Test',
    'EUR',
    'month',
    1299,
    true,
    'dang.apple.pro.monthly.test'
);

do $schema_contract$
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
    if not exists (
        select 1
          from information_schema.columns
         where table_schema = 'public'
           and table_name = 'organization_subscriptions'
           and column_name = 'apple_last_event_at'
           and data_type = 'timestamp with time zone'
    ) then
        raise exception 'organization_subscriptions.apple_last_event_at is missing';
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
        'public.apply_apple_subscription(uuid,text,text,text,text,timestamp with time zone,timestamp with time zone,boolean,text)'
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
$schema_contract$;

set local role authenticated;
select set_config('request.jwt.claim.sub', 'dddddddd-dddd-4ddd-8ddd-dddddddddddd', true);

do $lifecycle$
declare
    first_result record;
    replay_result record;
    stale_result record;
    past_due_result record;
    grace_result record;
    grace_expired_result record;
    v_count integer;
begin
    select * into first_result
      from public.apply_apple_subscription(
        '66666666-6666-4666-8666-666666666666',
        'dang.apple.pro.monthly.test',
        'apple-subscription:2000000123450000',
        'apple-transaction:2000000123456789',
        'active',
        now() + interval '30 days',
        now(),
        false,
        repeat('a', 64)
      );

    if first_result.subscription_status <> 'active'
       or first_result.cancel_at_period_end
       or first_result.was_replayed then
        raise exception 'Unexpected first Apple StoreKit activation result: %',
            row_to_json(first_result);
    end if;

    -- The same immutable transaction may be replayed after its signed expiry
    -- becomes effective. The database must refresh the derived status, not
    -- reject the transaction as a conflicting event.
    select * into replay_result
      from public.apply_apple_subscription(
        '66666666-6666-4666-8666-666666666666',
        'dang.apple.pro.monthly.test',
        'apple-subscription:2000000123450000',
        'apple-transaction:2000000123456789',
        'expired',
        first_result.current_period_end,
        now() + interval '1 minute',
        true,
        repeat('a', 64)
      );

    if not replay_result.was_replayed
       or replay_result.subscription_id <> first_result.subscription_id
       or replay_result.subscription_status <> 'expired'
       or not replay_result.cancel_at_period_end then
        raise exception 'Apple transaction replay did not refresh its derived status: %', row_to_json(replay_result);
    end if;

    -- A delayed older transaction must not roll back a newer entitlement.
    select * into stale_result
      from public.apply_apple_subscription(
        '66666666-6666-4666-8666-666666666666',
        'dang.apple.pro.monthly.test',
        'apple-subscription:2000000123450000',
        'apple-renewal-notification:older-event',
        'active',
        first_result.current_period_end,
        now() - interval '1 minute',
        false,
        repeat('c', 64)
      );

    if not stale_result.was_replayed
       or stale_result.current_period_end <> first_result.current_period_end
       or stale_result.subscription_status <> 'expired'
       or not stale_result.cancel_at_period_end then
        raise exception 'Older Apple transaction rolled back the current subscription';
    end if;

    select * into past_due_result
      from public.apply_apple_subscription(
        '66666666-6666-4666-8666-666666666666',
        'dang.apple.pro.monthly.test',
        'apple-subscription:2000000123450000',
        'apple-notification:billing-retry',
        'past_due',
        first_result.current_period_end,
        now() + interval '2 minutes',
        true,
        repeat('f', 64)
      );

    if past_due_result.subscription_status <> 'past_due' then
        raise exception 'Apple billing-retry state was not persisted: %', row_to_json(past_due_result);
    end if;

    select * into grace_result
      from public.apply_apple_subscription(
        '66666666-6666-4666-8666-666666666666',
        'dang.apple.pro.monthly.test',
        'apple-subscription:2000000123450000',
        'apple-notification:grace-period',
        'grace_period',
        now() + interval '40 days',
        now() + interval '3 minutes',
        true,
        repeat('b', 64)
      );

    if grace_result.subscription_status <> 'grace_period'
       or grace_result.current_period_end <= now() then
        raise exception 'Apple grace-period state or expiry was not persisted: %', row_to_json(grace_result);
    end if;

    select * into grace_expired_result
      from public.apply_apple_subscription(
        '66666666-6666-4666-8666-666666666666',
        'dang.apple.pro.monthly.test',
        'apple-subscription:2000000123450000',
        'apple-notification:grace-period-expired',
        'past_due',
        first_result.current_period_end,
        now() + interval '4 minutes',
        true,
        repeat('9', 64)
      );

    if grace_expired_result.subscription_status <> 'past_due'
       or grace_expired_result.current_period_end <> grace_result.current_period_end then
        raise exception 'Apple grace expiry regressed after grace period ended: %', row_to_json(grace_expired_result);
    end if;

    begin
        perform * from public.apply_apple_subscription(
            '77777777-7777-4777-8777-777777777777',
            'dang.apple.pro.monthly.test',
            'apple-subscription:2000000123450000',
            'apple-transaction:cross-tenant',
            'active',
            now() + interval '30 days',
            now() + interval '2 minutes',
            false,
            repeat('d', 64)
        );
        raise exception 'An Apple subscription was unexpectedly reassigned across organizations';
    exception
        when unique_violation then null;
    end;

    select count(*) into v_count
      from public.organization_subscriptions
     where provider = 'apple_iap'
       and provider_subscription_id = 'apple-subscription:2000000123450000'
       and organization_id = '66666666-6666-4666-8666-666666666666';

    if v_count <> 1 then
        raise exception 'Expected one tenant-bound Apple subscription, got %', v_count;
    end if;

    perform set_config(
        'request.jwt.claim.sub',
        'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
        true
    );
    begin
        perform public.apply_apple_subscription(
            '66666666-6666-4666-8666-666666666666',
            'dang.apple.pro.monthly.test',
            'apple-subscription:manager-attempt',
            'apple-transaction:manager-attempt',
            'active',
            now() + interval '30 days',
            now() + interval '2 minutes',
            false,
            repeat('e', 64)
        );
        raise exception 'A manager unexpectedly activated an Apple subscription';
    exception
        when insufficient_privilege then null;
    end;
end;
$lifecycle$;

set local role service_role;
select set_config('request.jwt.claim.role', 'service_role', true);

do $service_role_notification$
declare
    v_binding uuid;
    v_result record;
begin
    if not has_function_privilege(
        'service_role',
        'public.resolve_apple_subscription_binding(text)',
        'EXECUTE'
    ) then
        raise exception 'service_role cannot execute Apple subscription binding resolver';
    end if;
    if has_function_privilege(
        'authenticated',
        'public.resolve_apple_subscription_binding(text)',
        'EXECUTE'
    ) then
        raise exception 'authenticated role can execute Apple subscription binding resolver';
    end if;

    v_binding := public.resolve_apple_subscription_binding(
        'apple-subscription:2000000123450000'
    );
    if v_binding <> '66666666-6666-4666-8666-666666666666'::uuid then
        raise exception 'Apple service-role binding resolver returned an unexpected organization';
    end if;

    select * into v_result
      from public.apply_apple_subscription(
        '66666666-6666-4666-8666-666666666666',
        'dang.apple.pro.monthly.test',
        'apple-subscription:2000000123450000',
        'apple-transaction:2000000123456789',
        'expired',
        (select current_period_end
           from public.organization_subscriptions
          where provider = 'apple_iap'
            and provider_subscription_id = 'apple-subscription:2000000123450000'),
        (select apple_last_event_at
           from public.organization_subscriptions
          where provider = 'apple_iap'
            and provider_subscription_id = 'apple-subscription:2000000123450000'),
        true,
        repeat('a', 64)
      );
    if not v_result.was_replayed then
        raise exception 'Apple service-role notification replay was not idempotent';
    end if;
end;
$service_role_notification$;

reset role;
rollback;
