begin;

insert into public.organizations (id)
values
    ('11111111-1111-4111-8111-111111111111'),
    ('22222222-2222-4222-8222-222222222222');

create table public.billing_test_memberships (
    user_id uuid not null,
    organization_id uuid not null
);

insert into public.billing_test_memberships (user_id, organization_id)
values ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', '11111111-1111-4111-8111-111111111111');

create or replace function private.is_org_member(p_org_id uuid)
returns boolean
language sql
stable
security definer
set search_path = pg_catalog, public, auth
as $function$
    select exists (
        select 1
        from public.billing_test_memberships m
        where m.user_id = auth.uid()
          and m.organization_id = p_org_id
    );
$function$;

insert into public.billing_plans (code, name, currency, interval, price_minor, is_active)
values ('billing-test-monthly', 'Billing Test', 'EUR', 'month', 990, true);

set local role service_role;

insert into public.organization_subscriptions (
    organization_id, plan_id, provider, status, currency
)
select '11111111-1111-4111-8111-111111111111', id, 'manual', 'active', 'EUR'
from public.billing_plans
where code = 'billing-test-monthly';

insert into public.billing_usage_records (
    organization_id, idempotency_key, category, quantity, unit, unit_price_minor, currency
)
values (
    '11111111-1111-4111-8111-111111111111',
    'billing-usage-001', 'model_input', 2.5, '1k_tokens', 3, 'EUR'
);

insert into public.billing_ledger_entries (
    organization_id, entry_type, amount_minor, currency, source_type, source_id,
    idempotency_key, description
)
values (
    '11111111-1111-4111-8111-111111111111',
    'charge', 8, 'EUR', 'usage', 'billing-usage-001',
    'billing-ledger-001', 'Usage charge'
);

reset role;
set local role authenticated;
select set_config('request.jwt.claim.sub', 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', true);

do $test$
declare
    v_count integer;
begin
    select count(*) into v_count from public.organization_subscriptions;
    if v_count <> 1 then
        raise exception 'Tenant member should see exactly one subscription, got %', v_count;
    end if;

    select count(*) into v_count from public.billing_usage_records;
    if v_count <> 1 then
        raise exception 'Tenant member should see exactly one usage record, got %', v_count;
    end if;

    select count(*) into v_count from public.billing_ledger_entries;
    if v_count <> 1 then
        raise exception 'Tenant member should see exactly one ledger entry, got %', v_count;
    end if;

    begin
        insert into public.billing_usage_records (
            organization_id, idempotency_key, category, quantity, unit, unit_price_minor, currency
        ) values (
            '11111111-1111-4111-8111-111111111111',
            'client-write', 'compute', 1, 'second', 1, 'EUR'
        );
        raise exception 'Authenticated user unexpectedly wrote a billing usage record';
    exception
        when insufficient_privilege then null;
    end;
end;
$test$;

reset role;
set local role service_role;

do $service_role_permissions$
begin
    begin
        update public.billing_ledger_entries
           set description = 'service-role-tamper'
         where idempotency_key = 'billing-ledger-001';
        raise exception 'Service role unexpectedly updated the ledger';
    exception
        when insufficient_privilege then null;
    end;

    begin
        delete from public.billing_ledger_entries
         where idempotency_key = 'billing-ledger-001';
        raise exception 'Service role unexpectedly deleted the ledger';
    exception
        when insufficient_privilege then null;
    end;
end;
$service_role_permissions$;

reset role;

do $append_only$
begin
    begin
        update public.billing_ledger_entries
           set description = 'tampered'
         where idempotency_key = 'billing-ledger-001';
        raise exception 'Ledger update unexpectedly succeeded';
    exception
        when raise_exception then
            if sqlerrm <> 'Billing ledger entries are append-only' then
                raise;
            end if;
    end;

    begin
        delete from public.billing_ledger_entries
         where idempotency_key = 'billing-ledger-001';
        raise exception 'Ledger delete unexpectedly succeeded';
    exception
        when raise_exception then
            if sqlerrm <> 'Billing ledger entries are append-only' then
                raise;
            end if;
    end;
end;
$append_only$;

rollback;
