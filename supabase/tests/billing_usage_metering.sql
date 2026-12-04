begin;

do $privileges$
declare
    v_function oid := 'public.record_billing_usage(uuid,text,text,numeric,text,text,text,jsonb)'::regprocedure;
    v_public_execute boolean;
begin
    if not has_function_privilege('service_role', v_function, 'EXECUTE')
       or has_function_privilege('anon', v_function, 'EXECUTE')
       or has_function_privilege('authenticated', v_function, 'EXECUTE') then
        raise exception 'Billing usage RPC must be service-role-only';
    end if;
    select exists (
        select 1 from aclexplode(coalesce(
            (select proacl from pg_proc where oid = v_function),
            acldefault('f', (select proowner from pg_proc where oid = v_function))
        )) acl
        where acl.grantee = 0 and acl.privilege_type = 'EXECUTE'
    ) into v_public_execute;
    if v_public_execute then
        raise exception 'PUBLIC must not execute billing usage RPC';
    end if;
end;
$privileges$;


insert into public.organizations (id)
values ('33333333-3333-4333-8333-333333333333');

create table public.billing_metering_test_memberships (
    user_id uuid not null,
    organization_id uuid not null
);
insert into public.billing_metering_test_memberships (user_id, organization_id)
values ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', '33333333-3333-4333-8333-333333333333');

create or replace function private.is_org_member(p_org_id uuid)
returns boolean
language sql
stable
security definer
set search_path = pg_catalog, public, auth
as $function$
    select exists (
        select 1 from public.billing_metering_test_memberships m
        where m.user_id = auth.uid() and m.organization_id = p_org_id
    );
$function$;

insert into public.billing_plans (code, name, currency, interval, price_minor, is_active)
values ('metering-test', 'Metering Test', 'EUR', 'month', 0, true);

set local role service_role;
insert into public.organization_subscriptions (
    organization_id, plan_id, provider, status, currency
)
select '33333333-3333-4333-8333-333333333333', id, 'manual', 'active', 'EUR'
from public.billing_plans where code = 'metering-test';

insert into public.billing_usage_rates (
    category, unit, currency, unit_price_minor, provider, model
) values
    ('model_input', '1k_tokens', 'EUR', 10, null, null),
    ('model_input', '1k_tokens', 'EUR', 8, 'gemini', null),
    ('model_input', '1k_tokens', 'EUR', 5, 'gemini', 'gemini-flash');

reset role;
set local role authenticated;
select set_config('request.jwt.claim.role', 'authenticated', true);
select set_config('request.jwt.claim.sub', 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', true);

do $untrusted$
begin
    begin
        perform * from public.record_billing_usage(
            '33333333-3333-4333-8333-333333333333',
            'client-forged-metering',
            'compute', 999999, 'second', null, null, '{"source":"client"}'::jsonb
        );
        raise exception 'Authenticated user unexpectedly created a billing usage charge';
    exception
        when insufficient_privilege then null;
    end;
end;
$untrusted$;

reset role;
set local role service_role;
select set_config('request.jwt.claim.role', 'service_role', true);

do $metering$
declare
    first_result record;
    replay_result record;
    v_count integer;
begin
    select * into first_result from public.record_billing_usage(
        '33333333-3333-4333-8333-333333333333',
        'metering-idempotency-001',
        'model_input', 2.5, '1k_tokens', 'gemini', 'gemini-flash',
        '{"trace":"sql-test"}'::jsonb
    );
    if first_result.amount_minor <> 13 or first_result.currency <> 'EUR' or first_result.was_replayed then
        raise exception 'Unexpected first metering result: %', row_to_json(first_result);
    end if;

    select * into replay_result from public.record_billing_usage(
        '33333333-3333-4333-8333-333333333333',
        'metering-idempotency-001',
        'model_input', 2.5, '1k_tokens', 'gemini', 'gemini-flash',
        '{"trace":"sql-test"}'::jsonb
    );
    if replay_result.usage_record_id <> first_result.usage_record_id
       or replay_result.ledger_entry_id <> first_result.ledger_entry_id
       or not replay_result.was_replayed then
        raise exception 'Idempotent replay did not return original records';
    end if;

    select count(*) into v_count from public.billing_usage_records
     where organization_id = '33333333-3333-4333-8333-333333333333';
    if v_count <> 1 then raise exception 'Expected one usage row, got %', v_count; end if;
    select count(*) into v_count from public.billing_ledger_entries
     where organization_id = '33333333-3333-4333-8333-333333333333';
    if v_count <> 1 then raise exception 'Expected one ledger row, got %', v_count; end if;

    begin
        perform * from public.record_billing_usage(
            '33333333-3333-4333-8333-333333333333',
            'metering-idempotency-001',
            'model_input', 3, '1k_tokens', 'gemini', 'gemini-flash', '{}'::jsonb
        );
        raise exception 'Changed payload unexpectedly reused an idempotency key';
    exception
        when sqlstate '23505' then null;
    end;
end;
$metering$;

rollback;
