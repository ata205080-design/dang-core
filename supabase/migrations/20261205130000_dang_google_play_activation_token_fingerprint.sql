begin;

-- Replace the previous 8-argument RPC rather than leave an overload that
-- could be called without supplying the server-computed token fingerprint.
drop function if exists public.apply_google_play_subscription(
    uuid, text, text, text, text, timestamptz, boolean, text, text
);


-- A caller must never be able to write entitlements by invoking PostgREST
-- directly. The API authenticates the user, checks owner/admin membership,
-- verifies the Google-signed purchase, then invokes this RPC with its
-- server-held Supabase service credential.
create or replace function public.apply_google_play_subscription(
    p_organization_id uuid,
    p_product_id text,
    p_provider_subscription_id text,
    p_provider_event_id text,
    p_subscription_status text,
    p_current_period_end timestamptz,
    p_cancel_at_period_end boolean,
    p_payload_digest text,
    p_provider_token_fingerprint text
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
    if auth.role() is distinct from 'service_role' then
        raise exception 'Service role is required for verified Google Play entitlement writes'
            using errcode = '42501';
    end if;

    if p_organization_id is null
       or p_product_id is null or length(p_product_id) not between 1 and 200
       or p_provider_subscription_id is null
       or length(p_provider_subscription_id) not between 1 and 200
       or p_provider_event_id is null
       or length(p_provider_event_id) not between 1 and 200
       or p_payload_digest is null
       or length(p_payload_digest) not between 1 and 128
       or p_provider_token_fingerprint is null
       or p_provider_token_fingerprint !~ '^play-token:v1:[0-9a-f]{64}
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

        if v_subscription.cancel_at_period_end is distinct from p_cancel_at_period_end
           or (
               v_subscription.provider_token_fingerprint is not null
               and v_subscription.provider_token_fingerprint
                   is distinct from p_provider_token_fingerprint
           ) then
            raise exception 'Google Play replay conflicts with persisted purchase state'
                using errcode = '23505';
        end if;

        -- Safe one-way upgrade for a legacy row only when the verified
        -- provider subscription identifier resolves to this same row.
        update public.organization_subscriptions
           set provider_token_fingerprint = coalesce(
                   provider_token_fingerprint, p_provider_token_fingerprint
               ),
               updated_at = now()
         where id = v_subscription.id
           and (
               provider_token_fingerprint is null
               or provider_token_fingerprint = p_provider_token_fingerprint
           )
        returning * into v_subscription;

        if not found then
            raise exception 'Google Play token fingerprint conflicts with existing subscription'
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
        cancel_at_period_end, provider_token_fingerprint
    ) values (
        p_organization_id, v_plan.id, 'google_play',
        p_provider_subscription_id, p_subscription_status,
        v_plan.currency, now(), p_current_period_end,
        p_cancel_at_period_end, p_provider_token_fingerprint
    )
    on conflict (provider, provider_subscription_id) do update
       set plan_id = excluded.plan_id,
           status = excluded.status,
           current_period_end = excluded.current_period_end,
           cancel_at_period_end = excluded.cancel_at_period_end,
           provider_token_fingerprint = coalesce(
               public.organization_subscriptions.provider_token_fingerprint,
               excluded.provider_token_fingerprint
           ),
           updated_at = now()
     where public.organization_subscriptions.organization_id = excluded.organization_id
       and (
           public.organization_subscriptions.provider_token_fingerprint is null
           or public.organization_subscriptions.provider_token_fingerprint
               = excluded.provider_token_fingerprint
       )
    returning * into v_subscription;

    if not found then
        raise exception 'Google Play purchase is already linked to another organization'
            using errcode = '23505';
    end if;

    return query select
        v_subscription.id, v_subscription.plan_id, v_subscription.status,
        v_subscription.current_period_end, v_subscription.cancel_at_period_end, false;
end;
$function$;

revoke all on function public.apply_google_play_subscription(
    uuid, text, text, text, text, timestamptz, boolean, text
) from public, anon, authenticated, service_role;
grant execute on function public.apply_google_play_subscription(
    uuid, text, text, text, text, timestamptz, boolean, text
) to service_role;

commit;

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

    return query select
        v_subscription.id, v_subscription.plan_id, v_subscription.status,
        v_subscription.current_period_end, v_subscription.cancel_at_period_end, false;
end;
$function$;

revoke all on function public.apply_google_play_subscription(
    uuid, text, text, text, text, timestamptz, boolean, text
) from public, anon, authenticated, service_role;
grant execute on function public.apply_google_play_subscription(
    uuid, text, text, text, text, timestamptz, boolean, text
) to service_role;

commit;
