begin;

-- Usage quantities are trusted server telemetry, never client-declared input.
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
set search_path = pg_catalog
as $function$
declare
    v_currency text;
    v_unit_price_minor bigint;
    v_usage_id uuid;
    v_ledger_id uuid;
    v_amount bigint;
    v_existing public.billing_usage_records%rowtype;
begin
    if auth.role() is distinct from 'service_role' then
        raise exception 'Trusted server execution is required for billing usage'
            using errcode = '42501';
    end if;
    if p_organization_id is null
       or p_idempotency_key is null
       or length(btrim(p_idempotency_key)) not between 1 and 200 then
        raise exception 'Invalid billing usage identity or idempotency key'
            using errcode = '22023';
    end if;
    if p_category is null or p_category not in (
        'model_input', 'model_output', 'tool_execution', 'memory_storage',
        'knowledge_storage', 'workflow_execution', 'compute'
    ) then
        raise exception 'Invalid billing usage category' using errcode = '22023';
    end if;
    if p_unit is null or length(btrim(p_unit)) not between 1 and 64 then
        raise exception 'Invalid billing usage unit' using errcode = '22023';
    end if;
    if p_quantity is null or p_quantity <= 0
       or p_quantity::text in ('NaN', 'Infinity', '-Infinity') then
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

revoke all on function public.record_billing_usage(
    uuid, text, text, numeric, text, text, text, jsonb
) from public, anon, authenticated;
grant execute on function public.record_billing_usage(
    uuid, text, text, numeric, text, text, text, jsonb
) to service_role;

-- The canonical subscription status is the spelling already used by the
-- billing foundation and Python SubscriptionStatus.CANCELED.
create or replace function public.apply_google_play_rtdn(
    p_product_id text,
    p_provider_subscription_id text,
    p_provider_event_id text,
    p_subscription_status text,
    p_current_period_end timestamptz,
    p_cancel_at_period_end boolean,
    p_payload_digest text,
    p_event_published_at timestamptz
)
returns table (
    subscription_id uuid,
    subscription_status text,
    current_period_end timestamptz,
    was_replayed boolean
)
language plpgsql
security definer
set search_path = pg_catalog
as $function$
declare
    v_subscription public.organization_subscriptions%rowtype;
    v_existing_event public.billing_provider_events%rowtype;
begin
    if auth.role() is distinct from 'service_role' then
        raise exception 'Service role is required for Google Play RTDN'
            using errcode = '42501';
    end if;

    if p_product_id is null or length(p_product_id) not between 1 and 200
       or p_provider_subscription_id is null or length(p_provider_subscription_id) not between 1 and 200
       or p_provider_event_id is null or length(p_provider_event_id) not between 1 and 200
       or p_payload_digest is null or length(p_payload_digest) not between 1 and 128
       or p_event_published_at is null
       or p_subscription_status is null
       or p_subscription_status not in (
           'pending', 'active', 'past_due', 'grace_period', 'suspended', 'canceled', 'expired'
       )
       or p_current_period_end is null
       or p_cancel_at_period_end is null then
        raise exception 'Invalid Google Play RTDN state or event timestamp'
            using errcode = '22023';
    end if;

    select s.*
      into v_subscription
      from public.organization_subscriptions s
      join public.billing_plans p on p.id = s.plan_id
     where s.provider = 'google_play'
       and s.provider_subscription_id = p_provider_subscription_id
       and p.google_play_product_id = p_product_id
     for update of s;

    if not found then
        raise exception 'Google Play subscription is not linked to an organization'
            using errcode = 'P0002';
    end if;

    select *
      into v_existing_event
      from public.billing_provider_events e
     where e.provider = 'google_play'
       and e.provider_event_id = p_provider_event_id
     for update;

    if found then
        if v_existing_event.organization_id is distinct from v_subscription.organization_id
           or v_existing_event.payload_digest is distinct from p_payload_digest then
            raise exception 'Google Play RTDN replay conflicts with prior event data'
                using errcode = '23505';
        end if;
        return query select v_subscription.id, v_subscription.status,
                            v_subscription.current_period_end, true;
        return;
    end if;

    -- REVOKED (canceled) and EXPIRED are terminal for this purchase token.
    -- Auto-renew cancellation and restart-before-expiry remain ACTIVE with
    -- cancel_at_period_end true/false, so they are not blocked by this guard.
    -- A resubscribe after expiration or a replacement uses a new purchase token.
    if v_subscription.status in ('canceled', 'expired')
       and p_subscription_status <> v_subscription.status then
        insert into public.billing_provider_events (
            provider, provider_event_id, event_type, organization_id,
            payload_digest, processing_status, processed_at
        ) values (
            'google_play', p_provider_event_id,
            'subscription_terminal_' || v_subscription.status || '_ignored_' || p_subscription_status,
            v_subscription.organization_id, p_payload_digest,
            'ignored', now()
        );
        return query select v_subscription.id, v_subscription.status,
                            v_subscription.current_period_end, true;
        return;
    end if;

    if v_subscription.provider_state_event_at is not null
       and p_event_published_at <= v_subscription.provider_state_event_at then
        insert into public.billing_provider_events (
            provider, provider_event_id, event_type, organization_id,
            payload_digest, processing_status, processed_at
        ) values (
            'google_play', p_provider_event_id,
            'subscription_stale_' || p_subscription_status,
            v_subscription.organization_id, p_payload_digest,
            'ignored', now()
        );
        return query select v_subscription.id, v_subscription.status,
                            v_subscription.current_period_end, true;
        return;
    end if;

    insert into public.billing_provider_events (
        provider, provider_event_id, event_type, organization_id,
        payload_digest, processing_status, processed_at
    ) values (
        'google_play', p_provider_event_id,
        'subscription_' || p_subscription_status,
        v_subscription.organization_id, p_payload_digest,
        'processed', now()
    );

    update public.organization_subscriptions
       set status = p_subscription_status,
           current_period_end = p_current_period_end,
           cancel_at_period_end = p_cancel_at_period_end,
           provider_state_event_at = p_event_published_at,
           updated_at = now()
     where id = v_subscription.id
     returning * into v_subscription;

    return query select v_subscription.id, v_subscription.status,
                        v_subscription.current_period_end, false;
end;
$function$;

revoke all on function public.apply_google_play_rtdn(
    text, text, text, text, timestamptz, boolean, text, timestamptz
) from public, anon, authenticated;
grant execute on function public.apply_google_play_rtdn(
    text, text, text, text, timestamptz, boolean, text, timestamptz
) to service_role;

commit;
