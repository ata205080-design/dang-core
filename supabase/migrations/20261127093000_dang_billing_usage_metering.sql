begin;

create table public.billing_usage_rates (
    id uuid primary key default gen_random_uuid(),
    category text not null check (category in ('model_input', 'model_output', 'tool_execution', 'memory_storage', 'knowledge_storage', 'workflow_execution', 'compute')),
    unit text not null check (length(unit) between 1 and 64),
    currency text not null check (currency ~ '^[A-Z]{3}$'),
    unit_price_minor bigint not null check (unit_price_minor >= 0),
    provider text,
    model text,
    effective_from timestamptz not null default now(),
    effective_until timestamptz,
    is_active boolean not null default true,
    created_at timestamptz not null default now(),
    check (effective_until is null or effective_until > effective_from)
);
create index billing_usage_rates_lookup_idx
    on public.billing_usage_rates (category, unit, currency, effective_from desc)
    where is_active;
alter table public.billing_usage_rates enable row level security;
grant all on public.billing_usage_rates to service_role;

create or replace function public.record_billing_usage(
    p_organization_id uuid,
    p_idempotency_key text,
    p_category text,
    p_quantity numeric,
    p_unit text,
    p_provider text default null,
    p_model text default null,
    p_metadata jsonb default '{}'::jsonb
)
returns table (
    usage_record_id uuid,
    ledger_entry_id uuid,
    amount_minor bigint,
    currency text,
    was_replayed boolean
)
language plpgsql
security definer
set search_path = pg_catalog, public, private, auth
as $function$
declare
    v_currency text;
    v_unit_price_minor bigint;
    v_usage_id uuid;
    v_ledger_id uuid;
    v_amount bigint;
    v_existing public.billing_usage_records%rowtype;
begin
    if auth.uid() is null or not private.is_org_member(p_organization_id) then
        raise exception 'Active organization membership is required' using errcode = '42501';
    end if;
    if p_idempotency_key is null or length(btrim(p_idempotency_key)) not between 1 and 200 then
        raise exception 'Invalid idempotency key' using errcode = '22023';
    end if;
    if p_quantity is null or p_quantity <= 0 or p_quantity::text in ('NaN', 'Infinity', '-Infinity') then
        raise exception 'Usage quantity must be finite and positive' using errcode = '22023';
    end if;
    if p_metadata is null or jsonb_typeof(p_metadata) <> 'object' then
        raise exception 'Usage metadata must be a JSON object' using errcode = '22023';
    end if;

    select * into v_existing
      from public.billing_usage_records u
     where u.organization_id = p_organization_id
       and u.idempotency_key = p_idempotency_key;
    if found then
        if v_existing.category <> p_category
           or v_existing.quantity <> p_quantity
           or v_existing.unit <> p_unit
           or v_existing.provider is distinct from p_provider
           or v_existing.model is distinct from p_model
           or v_existing.metadata <> p_metadata then
            raise exception 'Idempotency key was reused with different usage data' using errcode = '23505';
        end if;
        select l.id into v_ledger_id
          from public.billing_ledger_entries l
         where l.organization_id = p_organization_id
           and l.idempotency_key = 'usage:' || p_idempotency_key;
        if v_ledger_id is null then
            raise exception 'Usage exists without its ledger entry; manual reconciliation required' using errcode = 'P0001';
        end if;
        return query select v_existing.id, v_ledger_id, v_existing.amount_minor, v_existing.currency, true;
        return;
    end if;

    select s.currency
      into v_currency
      from public.organization_subscriptions s
     where s.organization_id = p_organization_id
       and s.status in ('trialing', 'active', 'grace_period')
       and (s.current_period_end is null or s.current_period_end > now())
     order by s.created_at desc
     limit 1;
    if v_currency is null then
        raise exception 'An entitled subscription is required for metered usage' using errcode = 'P0001';
    end if;

    select r.unit_price_minor
      into v_unit_price_minor
      from public.billing_usage_rates r
     where r.category = p_category
       and r.unit = p_unit
       and r.currency = v_currency
       and r.is_active
       and r.effective_from <= now()
       and (r.effective_until is null or r.effective_until > now())
       and (r.provider is null or r.provider = p_provider)
       and (r.model is null or r.model = p_model)
     order by (r.provider is not null)::integer desc,
              (r.model is not null)::integer desc,
              r.effective_from desc
     limit 1;
    if v_unit_price_minor is null then
        raise exception 'No active billing rate matches this usage' using errcode = 'P0001';
    end if;

    insert into public.billing_usage_records (
        organization_id, idempotency_key, category, quantity, unit,
        unit_price_minor, currency, provider, model, metadata
    ) values (
        p_organization_id, p_idempotency_key, p_category, p_quantity, p_unit,
        v_unit_price_minor, v_currency, p_provider, p_model, p_metadata
    )
    on conflict (organization_id, idempotency_key) do nothing
    returning billing_usage_records.id, billing_usage_records.amount_minor
      into v_usage_id, v_amount;

    if v_usage_id is null then
        raise exception 'Concurrent usage insert detected; retry with the same idempotency key' using errcode = '40001';
    end if;

    insert into public.billing_ledger_entries (
        organization_id, entry_type, amount_minor, currency,
        source_type, source_id, idempotency_key, description
    ) values (
        p_organization_id, 'charge', v_amount, v_currency,
        'usage', v_usage_id::text, 'usage:' || p_idempotency_key,
        'Metered usage: ' || p_category
    )
    returning id into v_ledger_id;

    return query select v_usage_id, v_ledger_id, v_amount, v_currency, false;
end;
$function$;

revoke all on function public.record_billing_usage(uuid, text, text, numeric, text, text, text, jsonb) from public;
grant execute on function public.record_billing_usage(uuid, text, text, numeric, text, text, text, jsonb) to authenticated;

commit;
