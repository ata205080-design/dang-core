begin;

alter table public.organization_subscriptions
    add column if not exists provider_state_event_at timestamptz;

drop function if exists public.apply_google_play_rtdn(
    text, text, text, text, timestamptz, boolean, text
);

create function public.apply_google_play_rtdn(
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
