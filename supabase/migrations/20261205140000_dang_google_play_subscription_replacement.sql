begin;

-- A predecessor may transition to only one successor, even when Google emits
-- distinct RTDN message IDs for the same replacement. The predecessor row lock
-- serializes competing writers; this unique key is the durable invariant.
create table if not exists public.google_play_subscription_replacements (
    predecessor_subscription_id uuid primary key
        references public.organization_subscriptions(id) on delete restrict,
    successor_subscription_id uuid not null unique
        references public.organization_subscriptions(id) on delete restrict,
    organization_id uuid not null
        references public.organizations(id) on delete restrict,
    created_at timestamptz not null default now(),
    constraint google_play_subscription_replacements_distinct_subscriptions
        check (predecessor_subscription_id <> successor_subscription_id)
);

alter table public.google_play_subscription_replacements enable row level security;
revoke all on table public.google_play_subscription_replacements
    from public, anon, authenticated, service_role;

-- Atomic, service-role-only handoff from a verified predecessor token to a
-- verified successor token. Raw purchase tokens never enter this function.
create or replace function public.apply_google_play_subscription_replacement(
    p_organization_id uuid,
    p_predecessor_token_fingerprint text,
    p_successor_product_id text,
    p_successor_provider_subscription_id text,
    p_successor_provider_event_id text,
    p_successor_status text,
    p_successor_current_period_end timestamptz,
    p_successor_cancel_at_period_end boolean,
    p_successor_payload_digest text,
    p_successor_token_fingerprint text,
    p_event_published_at timestamptz,
    p_is_deferred boolean,
    p_predecessor_current_period_end timestamptz
)
returns table (
    subscription_id uuid,
    predecessor_subscription_id uuid,
    subscription_status text,
    was_replayed boolean
)
language plpgsql
security definer
set search_path = pg_catalog, public, auth
as $function$
declare
    v_predecessor public.organization_subscriptions%rowtype;
    v_successor public.organization_subscriptions%rowtype;
    v_plan public.billing_plans%rowtype;
    v_existing_event public.billing_provider_events%rowtype;
begin
    if auth.role() is distinct from 'service_role' then
        raise exception 'Service role is required for Google Play replacement'
            using errcode = '42501';
    end if;

    if p_organization_id is null
       or p_predecessor_token_fingerprint is null
       or p_successor_token_fingerprint is null
       or p_successor_status is null
       or p_predecessor_token_fingerprint !~ '^play-token:v1:[0-9a-f]{64}$'
       or p_successor_token_fingerprint !~ '^play-token:v1:[0-9a-f]{64}$'
       or p_predecessor_token_fingerprint = p_successor_token_fingerprint
       or p_successor_product_id is null or length(p_successor_product_id) not between 1 and 200
       or p_successor_provider_subscription_id is null
       or length(p_successor_provider_subscription_id) not between 1 and 200
       or p_successor_provider_event_id is null
       or length(p_successor_provider_event_id) not between 1 and 200
       or p_successor_status not in ('pending', 'active', 'past_due', 'grace_period', 'suspended', 'canceled', 'expired')
       or p_successor_current_period_end is null
       or p_successor_cancel_at_period_end is null
       or p_successor_payload_digest is null or length(p_successor_payload_digest) not between 1 and 128
       or p_event_published_at is null
       or p_is_deferred is null
       or p_predecessor_current_period_end is null then
        raise exception 'Invalid Google Play replacement data'
            using errcode = '22023';
    end if;

    select * into v_predecessor
      from public.organization_subscriptions
     where provider = 'google_play'
       and provider_token_fingerprint = p_predecessor_token_fingerprint
     for update;

    if not found or v_predecessor.organization_id is distinct from p_organization_id then
        raise exception 'Google Play predecessor is not bound to this organization'
            using errcode = '42501';
    end if;

    if v_predecessor.current_period_end is distinct from p_predecessor_current_period_end then
        raise exception 'Google Play predecessor expiry does not match verified state'
            using errcode = '23514';
    end if;

    if p_is_deferred and (
        v_predecessor.status not in ('trialing', 'active', 'grace_period')
        or v_predecessor.current_period_end <= now()
    ) then
        raise exception 'Deferred replacement requires a currently entitled predecessor'
            using errcode = '23514';
    end if;

    select * into v_plan
      from public.billing_plans
     where google_play_product_id = p_successor_product_id
       and is_active
     limit 1;

    if not found then
        raise exception 'Google Play successor product is not mapped to an active plan'
            using errcode = 'P0001';
    end if;

    select * into v_existing_event
      from public.billing_provider_events
     where provider = 'google_play'
       and provider_event_id = p_successor_provider_event_id
     for update;

    if found then
        if v_existing_event.organization_id is distinct from p_organization_id
           or v_existing_event.payload_digest is distinct from p_successor_payload_digest then
            raise exception 'Google Play replacement replay conflicts with prior event'
                using errcode = '23505';
        end if;

        select * into v_successor
          from public.organization_subscriptions
         where provider = 'google_play'
           and provider_token_fingerprint = p_successor_token_fingerprint
           and organization_id = p_organization_id;
        if not found then
            raise exception 'Replayed Google Play replacement has no successor subscription'
                using errcode = 'P0001';
        end if;

        return query select v_successor.id, v_predecessor.id, v_successor.status, true;
        return;
    end if;

    if v_predecessor.provider_state_event_at is not null
       and p_event_published_at <= v_predecessor.provider_state_event_at then
        raise exception 'Google Play replacement event is stale'
            using errcode = '22023';
    end if;

    if exists (
        select 1 from public.organization_subscriptions
         where provider = 'google_play'
           and provider_token_fingerprint = p_successor_token_fingerprint
    ) then
        raise exception 'Google Play successor token is already bound'
            using errcode = '23505';
    end if;

    if exists (
        select 1 from public.google_play_subscription_replacements as replacement_link
         where replacement_link.predecessor_subscription_id = v_predecessor.id
    ) then
        raise exception 'Google Play predecessor already has a successor'
            using errcode = '23505';
    end if;

    insert into public.billing_provider_events (
        provider, provider_event_id, event_type, organization_id,
        payload_digest, processing_status, processed_at
    ) values (
        'google_play', p_successor_provider_event_id,
        case when p_is_deferred then 'subscription_replacement_deferred'
             else 'subscription_replacement_immediate' end,
        p_organization_id, p_successor_payload_digest, 'processed', now()
    );

    update public.organization_subscriptions
       set status = case
               when p_is_deferred or status in ('canceled', 'expired') then status
               else 'canceled'
           end,
           cancel_at_period_end = p_is_deferred,
           provider_state_event_at = p_event_published_at,
           updated_at = now()
     where id = v_predecessor.id
    returning * into v_predecessor;

    insert into public.organization_subscriptions (
        organization_id, plan_id, provider, provider_subscription_id,
        status, currency, current_period_start, current_period_end,
        cancel_at_period_end, provider_token_fingerprint, provider_state_event_at
    ) values (
        p_organization_id, v_plan.id, 'google_play',
        p_successor_provider_subscription_id,
        case when p_is_deferred then 'pending' else p_successor_status end,
        v_plan.currency, now(), p_successor_current_period_end,
        p_successor_cancel_at_period_end, p_successor_token_fingerprint,
        p_event_published_at
    )
    returning * into v_successor;

    insert into public.google_play_subscription_replacements (
        predecessor_subscription_id, successor_subscription_id, organization_id
    ) values (
        v_predecessor.id, v_successor.id, p_organization_id
    );

    return query select v_successor.id, v_predecessor.id, v_successor.status, false;
end;
$function$;

revoke all on function public.apply_google_play_subscription_replacement(
    uuid, text, text, text, text, text, timestamptz, boolean, text, text, timestamptz, boolean, timestamptz
) from public, anon, authenticated, service_role;
grant execute on function public.apply_google_play_subscription_replacement(
    uuid, text, text, text, text, text, timestamptz, boolean, text, text, timestamptz, boolean, timestamptz
) to service_role;

commit;
