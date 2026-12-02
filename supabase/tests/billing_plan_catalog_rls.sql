begin;

insert into public.billing_plans (
    code, name, currency, interval, price_minor, is_active
) values
    ('catalog-active-contract', 'Active Catalog Contract', 'EUR', 'month', 100, true),
    ('catalog-inactive-contract', 'Inactive Catalog Contract', 'EUR', 'month', 200, false);

do $privileges$
begin
    if not has_table_privilege('authenticated', 'public.billing_plans', 'SELECT') then
        raise exception 'authenticated requires SELECT privilege on billing_plans';
    end if;
    if not has_table_privilege('anon', 'public.billing_plans', 'SELECT') then
        -- Table ACL is expected to remain denied for anon.
        return;
    end if;
    raise exception 'anon must not have direct SELECT privilege on billing_plans';
end;
$privileges$;

set local role authenticated;
select set_config('request.jwt.claim.role', 'authenticated', true);

do $catalog$
declare
    v_active integer;
    v_inactive integer;
begin
    select count(*) into v_active
      from public.billing_plans
     where code = 'catalog-active-contract';
    select count(*) into v_inactive
      from public.billing_plans
     where code = 'catalog-inactive-contract';

    if v_active <> 1 then
        raise exception 'Authenticated catalog must expose the active plan';
    end if;
    if v_inactive <> 0 then
        raise exception 'Authenticated catalog must hide inactive plans';
    end if;
end;
$catalog$;

rollback;
