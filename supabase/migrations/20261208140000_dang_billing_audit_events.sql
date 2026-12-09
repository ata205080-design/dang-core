-- Durable billing audit events share the entitlement transaction.
-- Existing verification, tenant binding, ordering, and replay semantics are preserved.
begin;

create or replace function public.apply_google_play_subscription(
    p_organization_id uuid,
    p_product_id text,
    p_provider_subscription_id text,
    p_provider_event_id text,
    p_subscription_status text,
    p_current_period_end timestamptz,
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
    if auth.uid() is null
       or not private.can_manage_org_billing(p_organization_id) then
        raise exception 'Active organization owner or admin role is required'
            using errcode = '42501';
    end if;

    if p_product_id is null or length(p_product_id) not between 1 and 200
       or p_provider_subscription_id is null
       or length(p_provider_subscription_id) not between 1 and 200
       or p_provider_event_id is null
       or length(p_provider_event_id) not between 1 and 200
       or p_payload_digest is null
       or length(p_payload_digest) not between 1 and 128
       or p_subscription_status is null
       or p_subscription_status not in (
           'pending', 'active', 'past_due', 'grace_period',
           'suspended', 'canceled', 'expired'
       )
       or p_current_period_end is null
       or p_cancel_at_period_end is null then
        raise exception 'Invalid Google Play subscription data'
            using errcode = '22023';
    end if;

    select * into v_plan
      from public.billing_plans
     where google_play_product_id = p_product_id
       and is_active
     limit 1;

    if not found then
        raise exception 'Google Play product is not mapped to an active plan'
            using errcode = 'P0001';
    end if;

    select * into v_existing_event
      from public.billing_provider_events
     where provider = 'google_play'
       and provider_event_id = p_provider_event_id
     for update;

    if found then
        if v_existing_event.organization_id is distinct from p_organization_id
           or v_existing_event.payload_digest <> p_payload_digest
           or v_existing_event.event_type <> ('subscription_' || p_subscription_status) then
            raise exception 'Google Play event replay conflicts with prior data'
                using errcode = '23505';
        end if;

        select * into v_subscription
          from public.organization_subscriptions
         where provider = 'google_play'
           and provider_subscription_id = p_provider_subscription_id
           and organization_id = p_organization_id;

        if not found then
            raise exception 'Previously processed purchase has no subscription'
                using errcode = 'P0001';
        end if;

        if v_subscription.cancel_at_period_end is distinct from p_cancel_at_period_end then
            raise exception 'Google Play replay conflicts with cancellation state'
                using errcode = '23505';
        end if;

        return query select
            v_subscription.id, v_subscription.plan_id, v_subscription.status,
            v_subscription.current_period_end, v_subscription.cancel_at_period_end, true;
        return;
    end if;

    insert into public.billing_provider_events (
        provider, provider_event_id, event_type, organization_id, payload_digest,
        processing_status, processed_at
    ) values (
        'google_play', p_provider_event_id,
        'subscription_' || p_subscription_status,
        p_organization_id, p_payload_digest, 'processed', now()
    );

    insert into public.organization_subscriptions (
        organization_id, plan_id, provider, provider_subscription_id,
        status, currency, current_period_start, current_period_end,
        cancel_at_period_end
    ) values (
        p_organization_id, v_plan.id, 'google_play',
        p_provider_subscription_id, p_subscription_status,
        v_plan.currency, now(), p_current_period_end,
        p_cancel_at_period_end
    )
    on conflict (provider, provider_subscription_id) do update
       set plan_id = excluded.plan_id,
           status = excluded.status,
           current_period_end = excluded.current_period_end,
           cancel_at_period_end = excluded.cancel_at_period_end,
           updated_at = now()
     where public.organization_subscriptions.organization_id = excluded.organization_id
    returning * into v_subscription;

    if not found then
        raise exception 'Google Play purchase is already linked to another organization'
            using errcode = '23505';
    end if;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id,
        outcome, details
    ) values (
        p_organization_id, auth.uid(), 'billing.purchase.verified',
        'subscription', v_subscription.id::text, 'success',
        jsonb_build_object(
            'provider', 'google_play',
            'status', v_subscription.status,
            'source', 'purchase_verification',
            'idempotency_key_hash', p_payload_digest
        )
    );

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id,
        outcome, details
    ) values (
        p_organization_id, auth.uid(), 'billing.subscription.changed',
        'subscription', v_subscription.id::text, 'success',
        jsonb_build_object(
            'provider', 'google_play',
            'status', v_subscription.status,
            'source', 'purchase_verification',
            'idempotency_key_hash', p_payload_digest
        )
    );

    return query select
        v_subscription.id, v_subscription.plan_id, v_subscription.status,
        v_subscription.current_period_end, v_subscription.cancel_at_period_end, false;
end;
$function$;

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
set search_path = pg_catalog, public, private, auth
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
           'pending', 'active', 'past_due', 'grace_period', 'suspended', 'cancelled', 'expired'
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

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id,
        outcome, details
    ) values (
        v_subscription.organization_id, null, 'billing.subscription.changed',
        'subscription', v_subscription.id::text, 'success',
        jsonb_build_object(
            'provider', 'google_play',
            'status', v_subscription.status,
            'source', 'google_play_rtdn',
            'idempotency_key_hash', p_payload_digest
        )
    );

    return query select v_subscription.id, v_subscription.status,
                        v_subscription.current_period_end, false;
end;
$function$;

commit;
