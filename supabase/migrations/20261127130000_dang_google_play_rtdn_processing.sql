begin;

-- Google Play product IDs are configured per plan and are not app-wide constants.
alter table public.billing_plans
    add column if not exists google_play_product_id text;

create unique index if not exists billing_plans_google_play_product_id_uidx
    on public.billing_plans (google_play_product_id)
    where google_play_product_id is not null;

-- Pub/Sub is authenticated independently from end-user sessions. Only the
-- trusted API service role may apply an RTDN state after re-verifying it with
-- the Google Play Developer API.
create or replace function public.apply_google_play_rtdn(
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
        raise exception 'Invalid Google Play RTDN state'
            using errcode = '22023';
    end if;

    select s.* into v_subscription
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

    select * into v_existing_event
      from public.billing_provider_events
     where provider = 'google_play'
       and provider_event_id = p_provider_event_id
     for update;

    if found then
        if v_existing_event.organization_id is distinct from v_subscription.organization_id
           or v_existing_event.payload_digest <> p_payload_digest
           or v_existing_event.event_type <> ('subscription_' || p_subscription_status) then
            raise exception 'Google Play RTDN event replay conflicts with prior data'
                using errcode = '23505';
        end if;

        return query select
            v_subscription.id,
            v_subscription.status,
            v_subscription.current_period_end,
            true;
        return;
    end if;

    insert into public.billing_provider_events (
        provider, provider_event_id, event_type, organization_id, payload_digest,
        processing_status, processed_at
    ) values (
        'google_play',
        p_provider_event_id,
        'subscription_' || p_subscription_status,
        v_subscription.organization_id,
        p_payload_digest,
        'processed',
        now()
    );

    update public.organization_subscriptions
       set status = p_subscription_status,
           current_period_end = p_current_period_end,
           cancel_at_period_end = p_cancel_at_period_end,
           updated_at = now()
     where id = v_subscription.id
    returning * into v_subscription;

    return query select
        v_subscription.id,
        v_subscription.status,
        v_subscription.current_period_end,
        false;
end;
$function$;

revoke all on function public.apply_google_play_rtdn(
    text, text, text, text, timestamptz, boolean, text
) from public, anon, authenticated;
grant execute on function public.apply_google_play_rtdn(
    text, text, text, text, timestamptz, boolean, text
) to service_role;

commit;
