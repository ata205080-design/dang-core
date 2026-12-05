begin;

-- StoreKit 2 auto-renewable subscriptions use a separate provider identity.
-- Existing Google Play, Stripe, Mollie, and manual billing records are unchanged.
alter table public.organization_subscriptions
    drop constraint if exists organization_subscriptions_provider_check;

alter table public.organization_subscriptions
    add constraint organization_subscriptions_provider_check
    check (provider in ('google_play', 'apple_iap', 'stripe', 'mollie', 'manual'));

alter table public.billing_plans
    add column apple_product_id text;

create unique index billing_plans_apple_product_id_uidx
    on public.billing_plans (apple_product_id)
    where apple_product_id is not null;

alter table public.organization_subscriptions
    add column apple_last_event_at timestamptz;

-- The client submits a StoreKit 2 JWS. The API verifies Apple's certificate
-- chain and organization appAccountToken before calling this authenticated RPC.
-- Only a SHA-256 digest and provider identifiers are persisted, never the JWS.
drop function if exists public.apply_apple_subscription(
    uuid, text, text, text, text, timestamptz, boolean, text
);

create or replace function public.apply_apple_subscription(
    p_organization_id uuid,
    p_product_id text,
    p_provider_subscription_id text,
    p_provider_event_id text,
    p_subscription_status text,
    p_current_period_end timestamptz,
    p_provider_event_at timestamptz,
    p_cancel_at_period_end boolean,
    p_payload_digest text
)
returns table (
    subscription_id uuid,
    plan_id uuid,
    subscription_status text,
    current_period_end timestamptz,
    cancel_at_period_end boolean,
    was_replayed boolean
)
language plpgsql
security definer
set search_path = pg_catalog, public, private, auth
as $function$
declare
    v_plan public.billing_plans%rowtype;
    v_existing_event public.billing_provider_events%rowtype;
    v_subscription public.organization_subscriptions%rowtype;
begin
    if auth.role() is distinct from 'service_role'
       and (
           auth.uid() is null
           or not private.can_manage_org_billing(p_organization_id)
       ) then
        raise exception 'Active organization owner or admin role is required'
            using errcode = '42501';
    end if;

    if p_product_id is null or length(p_product_id) not between 1 and 200
       or p_provider_subscription_id is null
       or length(p_provider_subscription_id) not between 1 and 200
       or p_provider_event_id is null
       or length(p_provider_event_id) not between 1 and 200
       or p_payload_digest is null
       or length(p_payload_digest) <> 64
       or p_subscription_status is null
       or p_subscription_status not in ('active', 'past_due', 'grace_period', 'canceled', 'expired')
       or p_current_period_end is null
       or p_provider_event_at is null
       or p_cancel_at_period_end is null then
        raise exception 'Invalid Apple StoreKit subscription data'
            using errcode = '22023';
    end if;

    select * into v_plan
      from public.billing_plans
     where apple_product_id = p_product_id
       and is_active
     limit 1;

    if not found then
        raise exception 'Apple product is not mapped to an active plan'
            using errcode = 'P0001';
    end if;

    select * into v_existing_event
      from public.billing_provider_events
     where provider = 'apple_iap'
       and provider_event_id = p_provider_event_id
     for update;

    if found then
        if v_existing_event.organization_id is distinct from p_organization_id
           or v_existing_event.payload_digest <> p_payload_digest
           or v_existing_event.event_type <> 'storekit_transaction_verified' then
            raise exception 'Apple transaction replay conflicts with prior data'
                using errcode = '23505';
        end if;

        select * into v_subscription
          from public.organization_subscriptions
         where provider = 'apple_iap'
           and provider_subscription_id = p_provider_subscription_id
           and organization_id = p_organization_id;

        if not found then
            raise exception 'Previously processed Apple transaction has no subscription'
                using errcode = 'P0001';
        end if;

        -- The same immutable transaction can be submitted after its expiry or
        -- revocation state changes. Refresh derived status only when this
        -- transaction is not older than the currently stored subscription.
        if v_subscription.apple_last_event_at is null
           or p_provider_event_at > v_subscription.apple_last_event_at then
            update public.organization_subscriptions
               set status = p_subscription_status,
                   current_period_end = greatest(v_subscription.current_period_end, p_current_period_end),
                   cancel_at_period_end = p_cancel_at_period_end,
                   apple_last_event_at = p_provider_event_at,
                   updated_at = now()
             where id = v_subscription.id;
        elsif p_provider_event_at = v_subscription.apple_last_event_at
           and p_subscription_status = 'expired'
           and v_subscription.status = 'active'
           and p_current_period_end <= now() then
            -- A transaction can naturally expire without a new Apple event.
            -- Permit this derived status transition without changing renewal
            -- preference or allowing an equal-timestamp event to rewrite it.
            update public.organization_subscriptions
               set status = 'expired',
                   current_period_end = greatest(v_subscription.current_period_end, p_current_period_end),
                   updated_at = now()
             where id = v_subscription.id;
        end if;

        select * into v_subscription
          from public.organization_subscriptions
         where id = v_subscription.id;

        return query select
            v_subscription.id, v_subscription.plan_id, v_subscription.status,
            v_subscription.current_period_end, v_subscription.cancel_at_period_end, true;
        return;
    end if;

    insert into public.billing_provider_events (
        provider, provider_event_id, event_type, organization_id, payload_digest,
        processing_status, processed_at
    ) values (
        'apple_iap', p_provider_event_id,
        'storekit_transaction_verified',
        p_organization_id, p_payload_digest, 'processed', now()
    );

    insert into public.organization_subscriptions (
        organization_id, plan_id, provider, provider_subscription_id,
        status, currency, current_period_start, current_period_end,
        cancel_at_period_end, apple_last_event_at
    ) values (
        p_organization_id, v_plan.id, 'apple_iap',
        p_provider_subscription_id, p_subscription_status,
        v_plan.currency, now(), p_current_period_end,
        p_cancel_at_period_end, p_provider_event_at
    )
    on conflict (provider, provider_subscription_id) do update
       set plan_id = excluded.plan_id,
           status = excluded.status,
           current_period_end = greatest(public.organization_subscriptions.current_period_end, excluded.current_period_end),
           cancel_at_period_end = excluded.cancel_at_period_end,
           apple_last_event_at = excluded.apple_last_event_at,
           updated_at = now()
     where public.organization_subscriptions.organization_id = excluded.organization_id
       and excluded.apple_last_event_at >
           coalesce(public.organization_subscriptions.apple_last_event_at, '-infinity'::timestamptz)
    returning * into v_subscription;

    if not found then
        select * into v_subscription
          from public.organization_subscriptions
         where provider = 'apple_iap'
           and provider_subscription_id = p_provider_subscription_id
         for update;

        if not found
           or v_subscription.organization_id is distinct from p_organization_id then
            raise exception 'Apple subscription is already linked to another organization'
                using errcode = '23505';
        end if;

        -- A delayed older transaction must never roll back a newer entitlement.
        return query select
            v_subscription.id, v_subscription.plan_id, v_subscription.status,
            v_subscription.current_period_end, v_subscription.cancel_at_period_end, true;
        return;
    end if;

    return query select
        v_subscription.id, v_subscription.plan_id, v_subscription.status,
        v_subscription.current_period_end, v_subscription.cancel_at_period_end, false;
end;
$function$;

revoke all on function public.apply_apple_subscription(
    uuid, text, text, text, text, timestamptz, timestamptz, boolean, text
) from public, anon;
grant execute on function public.apply_apple_subscription(
    uuid, text, text, text, text, timestamptz, timestamptz, boolean, text
) to authenticated, service_role;

create or replace function public.resolve_apple_subscription_binding(
    p_provider_subscription_id text
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public, auth
as $function$
declare
    v_organization_id uuid;
begin
    if auth.role() is distinct from 'service_role' then
        raise exception 'Service role is required'
            using errcode = '42501';
    end if;
    if p_provider_subscription_id is null
       or length(p_provider_subscription_id) not between 1 and 200 then
        raise exception 'Invalid Apple subscription reference'
            using errcode = '22023';
    end if;

    select organization_id
      into v_organization_id
      from public.organization_subscriptions
     where provider = 'apple_iap'
       and provider_subscription_id = p_provider_subscription_id
     limit 1;

    return v_organization_id;
end;
$function$;

revoke all on function public.resolve_apple_subscription_binding(text)
    from public, anon, authenticated;
grant execute on function public.resolve_apple_subscription_binding(text)
    to service_role;

commit;
