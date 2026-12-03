begin;

insert into public.organizations (id)
values ('88888888-8888-4888-8888-888888888888');

insert into public.billing_plans (
    code, name, currency, interval, price_minor, is_active, google_play_product_id
) values (
    'rtdn-binding-contract', 'RTDN Binding Contract', 'EUR', 'month', 500, true,
    'dang.binding.contract'
);

insert into public.organization_subscriptions (
    organization_id, plan_id, provider, provider_subscription_id,
    status, currency, current_period_start, current_period_end
)
select
    '88888888-8888-4888-8888-888888888888',
    id,
    'google_play',
    'play-subscription:binding-contract',
    'active',
    currency,
    now(),
    now() + interval '30 days'
from public.billing_plans
where code = 'rtdn-binding-contract';

do $privileges$
declare
    v_function oid;
    v_public_execute boolean;
begin
    v_function := 'public.resolve_google_play_subscription_binding(text,text)'::regprocedure;

    if not exists (
        select 1
          from pg_proc p
         where p.oid = v_function
           and p.prosecdef
           and p.proowner = (select oid from pg_roles where rolname = current_user)
           and p.proconfig @> array['search_path=pg_catalog, public, auth']::text[]
    ) then
        raise exception 'Binding lookup owner/SECURITY DEFINER/fixed search_path contract failed';
    end if;

    if not has_function_privilege('service_role', v_function, 'EXECUTE') then
        raise exception 'service_role must be able to execute binding lookup';
    end if;
    if has_function_privilege('anon', v_function, 'EXECUTE') then
        raise exception 'anon must not be able to execute binding lookup';
    end if;
    if has_function_privilege('authenticated', v_function, 'EXECUTE') then
        raise exception 'authenticated must not be able to execute binding lookup';
    end if;

    select exists (
        select 1
        from aclexplode(coalesce(
            (select proacl from pg_proc where oid = v_function),
            acldefault('f', (select proowner from pg_proc where oid = v_function))
        )) acl
        where acl.grantee = 0
          and acl.privilege_type = 'EXECUTE'
    ) into v_public_execute;

    if v_public_execute then
        raise exception 'PUBLIC must not have EXECUTE on binding lookup';
    end if;
end;
$privileges$;

set local role service_role;
select set_config('request.jwt.claim.role', 'service_role', true);

do $binding$
declare
    v_org uuid;
begin
    v_org := public.resolve_google_play_subscription_binding(
        'dang.binding.contract',
        'play-subscription:binding-contract'
    );
    if v_org <> '88888888-8888-4888-8888-888888888888'::uuid then
        raise exception 'Binding lookup returned the wrong organization';
    end if;

    v_org := public.resolve_google_play_subscription_binding(
        'wrong.product.id',
        'play-subscription:binding-contract'
    );
    if v_org is not null then
        raise exception 'Mismatched product must not resolve an organization';
    end if;

    v_org := public.resolve_google_play_subscription_binding(
        'dang.binding.contract',
        'play-subscription:missing'
    );
    if v_org is not null then
        raise exception 'Unknown subscription must not resolve an organization';
    end if;

    begin
        perform public.resolve_google_play_subscription_binding('', 'x');
        raise exception 'Malformed binding lookup unexpectedly succeeded';
    exception
        when sqlstate '22023' then null;
    end;
end;
$binding$;

reset role;
set local role anon;
select set_config('request.jwt.claim.role', 'anon', true);
do $anon_denied$
begin
    begin
        perform public.resolve_google_play_subscription_binding(
            'dang.binding.contract', 'play-subscription:binding-contract'
        );
        raise exception 'anon unexpectedly executed the service-only RPC';
    exception
        when insufficient_privilege then null;
    end;
end;
$anon_denied$;

reset role;
set local role authenticated;
select set_config('request.jwt.claim.role', 'authenticated', true);
do $authenticated_denied$
begin
    begin
        perform public.resolve_google_play_subscription_binding(
            'dang.binding.contract', 'play-subscription:binding-contract'
        );
        raise exception 'authenticated unexpectedly executed the service-only RPC';
    exception
        when insufficient_privilege then null;
    end;
end;
$authenticated_denied$;

rollback;
