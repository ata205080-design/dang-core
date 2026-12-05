begin;

insert into public.organizations (id)
values ('88888888-8888-4888-8888-888888888889');

insert into public.billing_plans (
    code, name, currency, interval, price_minor, is_active, google_play_product_id
) values (
    'token-fingerprint-contract', 'Token Fingerprint Contract', 'EUR', 'month', 500, true,
    'dang.token.fingerprint'
);

insert into public.organization_subscriptions (
    organization_id, plan_id, provider, provider_subscription_id,
    provider_token_fingerprint, status, currency, current_period_start, current_period_end
)
select
    '88888888-8888-4888-8888-888888888889',
    id,
    'google_play',
    'play-subscription:fingerprint-contract',
    'play-token:v1:' || repeat('a', 64),
    'active',
    currency,
    now(),
    now() + interval '30 days'
from public.billing_plans
where code = 'token-fingerprint-contract';

-- Legacy Google Play subscriptions are deliberately left unindexed/unresolvable.
insert into public.organization_subscriptions (
    organization_id, plan_id, provider, provider_subscription_id,
    status, currency, current_period_start, current_period_end
)
select
    '88888888-8888-4888-8888-888888888889',
    id,
    'google_play',
    'play-subscription:legacy-fingerprint-contract',
    'active',
    currency,
    now(),
    now() + interval '30 days'
from public.billing_plans
where code = 'token-fingerprint-contract';

do $schema$
declare
    v_function oid := 'public.resolve_google_play_token_predecessor(text)'::regprocedure;
begin
    if not has_function_privilege('service_role', v_function, 'EXECUTE')
       or has_function_privilege('anon', v_function, 'EXECUTE')
       or has_function_privilege('authenticated', v_function, 'EXECUTE') then
        raise exception 'Token predecessor lookup grants are not service-role-only';
    end if;
    if exists (
        select 1
        from aclexplode(coalesce(
            (select proacl from pg_proc where oid = v_function),
            acldefault('f', (select proowner from pg_proc where oid = v_function))
        )) acl
        where acl.grantee = 0 and acl.privilege_type = 'EXECUTE'
    ) then
        raise exception 'PUBLIC must not execute token predecessor lookup';
    end if;
    if (select count(*) from public.organization_subscriptions
         where organization_id = '88888888-8888-4888-8888-888888888889'::uuid
           and provider = 'google_play'
           and provider_token_fingerprint is null) <> 1 then
        raise exception 'Legacy rows must remain NULL and must not be backfilled';
    end if;
end;
$schema$;

do $constraints$
declare
    v_plan uuid;
begin
    select id into v_plan from public.billing_plans
     where code = 'token-fingerprint-contract';

    begin
        insert into public.organization_subscriptions (
            organization_id, plan_id, provider, provider_subscription_id,
            provider_token_fingerprint, status, currency
        ) values (
            '88888888-8888-4888-8888-888888888889',
            v_plan,
            'google_play',
            'play-subscription:duplicate-fingerprint',
            'play-token:v1:' || repeat('a', 64),
            'active',
            'EUR'
        );
        raise exception 'Duplicate Google Play fingerprint unexpectedly inserted';
    exception when unique_violation then null;
    end;

    begin
        insert into public.organization_subscriptions (
            organization_id, plan_id, provider, provider_subscription_id,
            provider_token_fingerprint, status, currency
        ) values (
            '88888888-8888-4888-8888-888888888889',
            v_plan,
            'google_play',
            'play-subscription:invalid-fingerprint',
            'not-a-fingerprint',
            'active',
            'EUR'
        );
        raise exception 'Malformed fingerprint unexpectedly inserted';
    exception when check_violation then null;
    end;

    begin
        insert into public.organization_subscriptions (
            organization_id, plan_id, provider, provider_subscription_id,
            provider_token_fingerprint, status, currency
        ) values (
            '88888888-8888-4888-8888-888888888889',
            v_plan,
            'manual',
            'manual-subscription:fingerprint',
            'play-token:v1:' || repeat('c', 64),
            'active',
            'EUR'
        );
        raise exception 'Non-Google provider unexpectedly accepted a Play fingerprint';
    exception when check_violation then null;
    end;
end;
$constraints$;

set local role service_role;
select set_config('request.jwt.claim.role', 'service_role', true);

do $lookup$
declare
    v_row record;
begin
    select * into v_row
      from public.resolve_google_play_token_predecessor(
        'play-token:v1:' || repeat('a', 64)
      );

    if v_row.organization_id <> '88888888-8888-4888-8888-888888888889'::uuid
       or v_row.product_id <> 'dang.token.fingerprint'
       or v_row.subscription_status <> 'active'
       or v_row.subscription_id is null
       or v_row.plan_id is null then
        raise exception 'Fingerprint lookup returned incorrect predecessor metadata';
    end if;

    if exists (
        select 1
          from public.resolve_google_play_token_predecessor(
              'play-token:v1:' || repeat('b', 64)
          )
    ) then
        raise exception 'Unknown fingerprint unexpectedly resolved';
    end if;

    begin
        perform * from public.resolve_google_play_token_predecessor('invalid');
        raise exception 'Malformed fingerprint unexpectedly resolved';
    exception when sqlstate '22023' then null;
    end;
end;
$lookup$;

reset role;
set local role anon;
select set_config('request.jwt.claim.role', 'anon', true);
do $anon_denied$
begin
    begin
        perform * from public.resolve_google_play_token_predecessor(
            'play-token:v1:' || repeat('a', 64)
        );
        raise exception 'anon unexpectedly executed predecessor lookup';
    exception when insufficient_privilege then null;
    end;
end;
$anon_denied$;

reset role;
set local role authenticated;
select set_config('request.jwt.claim.role', 'authenticated', true);
do $authenticated_denied$
begin
    begin
        perform * from public.resolve_google_play_token_predecessor(
            'play-token:v1:' || repeat('a', 64)
        );
        raise exception 'authenticated unexpectedly executed predecessor lookup';
    exception when insufficient_privilege then null;
    end;
end;
$authenticated_denied$;

rollback;
