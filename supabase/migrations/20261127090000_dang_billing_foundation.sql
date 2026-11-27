begin;

-- Additive billing foundation. No existing DANG tables, policies, or RPCs are altered.
create table public.billing_plans (
    id uuid primary key default gen_random_uuid(),
    code text not null unique,
    name text not null,
    currency text not null check (currency ~ '^[A-Z]{3}$'),
    interval text not null check (interval in ('month', 'year', 'one_time')),
    price_minor bigint not null check (price_minor >= 0),
    included_usage jsonb not null default '{}'::jsonb check (jsonb_typeof(included_usage) = 'object'),
    features jsonb not null default '{}'::jsonb check (jsonb_typeof(features) = 'object'),
    is_active boolean not null default false,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create table public.organization_subscriptions (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations(id) on delete restrict,
    plan_id uuid not null references public.billing_plans(id) on delete restrict,
    provider text not null check (provider in ('google_play', 'stripe', 'mollie', 'manual')),
    provider_customer_id text,
    provider_subscription_id text,
    status text not null check (status in ('pending', 'trialing', 'active', 'past_due', 'grace_period', 'suspended', 'canceled', 'expired')),
    currency text not null check (currency ~ '^[A-Z]{3}$'),
    current_period_start timestamptz,
    current_period_end timestamptz,
    cancel_at_period_end boolean not null default false,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    unique (provider, provider_subscription_id)
);
create index organization_subscriptions_tenant_status_idx
    on public.organization_subscriptions (organization_id, status, current_period_end desc);

create table public.billing_usage_records (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations(id) on delete restrict,
    idempotency_key text not null check (length(idempotency_key) between 1 and 200),
    category text not null check (category in ('model_input', 'model_output', 'tool_execution', 'memory_storage', 'knowledge_storage', 'workflow_execution', 'compute')),
    quantity numeric(24, 8) not null check (quantity > 0),
    unit text not null,
    unit_price_minor bigint not null check (unit_price_minor >= 0),
    amount_minor bigint generated always as (round(quantity * unit_price_minor)::bigint) stored,
    currency text not null check (currency ~ '^[A-Z]{3}$'),
    provider text,
    model text,
    metadata jsonb not null default '{}'::jsonb check (jsonb_typeof(metadata) = 'object'),
    occurred_at timestamptz not null default now(),
    unique (organization_id, idempotency_key)
);
create index billing_usage_tenant_time_idx on public.billing_usage_records (organization_id, occurred_at desc);

create table public.billing_ledger_entries (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations(id) on delete restrict,
    entry_type text not null check (entry_type in ('charge', 'payment', 'refund', 'credit', 'adjustment')),
    amount_minor bigint not null check (amount_minor >= 0),
    currency text not null check (currency ~ '^[A-Z]{3}$'),
    source_type text not null,
    source_id text not null,
    idempotency_key text not null,
    description text not null,
    created_at timestamptz not null default now(),
    unique (organization_id, idempotency_key)
);
create index billing_ledger_tenant_time_idx on public.billing_ledger_entries (organization_id, created_at desc);

-- Financial ledger entries are append-only, including for the application service role.
create or replace function private.reject_billing_ledger_mutation()
returns trigger
language plpgsql
set search_path = pg_catalog
as $function$
begin
    raise exception 'Billing ledger entries are append-only';
end;
$function$;

create trigger billing_ledger_entries_append_only
before update or delete on public.billing_ledger_entries
for each row execute function private.reject_billing_ledger_mutation();

create table public.billing_provider_events (
    id uuid primary key default gen_random_uuid(),
    provider text not null,
    provider_event_id text not null,
    event_type text not null,
    organization_id uuid references public.organizations(id) on delete set null,
    payload_digest text not null,
    processing_status text not null default 'received' check (processing_status in ('received', 'processed', 'ignored', 'failed')),
    received_at timestamptz not null default now(),
    processed_at timestamptz,
    unique (provider, provider_event_id)
);

-- Authenticated users can inspect only their own organization's billing state.
-- All writes and provider-event processing remain server/service-role only.
DO $$
DECLARE table_name text;
BEGIN
    FOREACH table_name IN ARRAY ARRAY[
        'organization_subscriptions', 'billing_usage_records', 'billing_ledger_entries'
    ] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', table_name);
        EXECUTE format('GRANT SELECT ON public.%I TO authenticated', table_name);
        IF table_name = 'billing_ledger_entries' THEN
            EXECUTE format('GRANT SELECT, INSERT ON public.%I TO service_role', table_name);
        ELSE
            EXECUTE format('GRANT ALL ON public.%I TO service_role', table_name);
        END IF;
        EXECUTE format(
            'CREATE POLICY %I ON public.%I FOR SELECT TO authenticated USING (private.is_org_member(organization_id))',
            table_name || '_select_org_member', table_name
        );
    END LOOP;
END $$;

ALTER TABLE public.billing_plans ENABLE ROW LEVEL SECURITY;
GRANT SELECT ON public.billing_plans TO authenticated;
GRANT ALL ON public.billing_plans TO service_role;
CREATE POLICY billing_plans_select_active ON public.billing_plans
    FOR SELECT TO authenticated USING (is_active);

ALTER TABLE public.billing_provider_events ENABLE ROW LEVEL SECURITY;
GRANT ALL ON public.billing_provider_events TO service_role;

commit;
