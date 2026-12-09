begin;

insert into public.organizations (id)
values ('66666666-6666-4666-8666-666666666666');

insert into public.billing_plans (
    code, name, currency, interval, price_minor, is_active, google_play_product_id
)
values (
    'google-play-rtdn-processing-test',
    'Google Play RTDN Processing Test',
    'EUR',
    'month',
    999,
    true,
    'dingdang.rtdn.test'
);

insert into public.organization_subscriptions (
    organization_id,
    plan_id,
    provider,
    provider_subscription_id,
    status,
    currency,
    current_period_start,
    current_period_end
)
select
    '66666666-6666-4666-8666-666666666666',
    id,
    'google_play',
    'play-subscription:rtdn-test-digest',
    'active',
    currency,
    now(),
    '2026-12-27T00:00:00Z'
from public.billing_plans
where code = 'google-play-rtdn-processing-test';

set local role service_role;
select set_config('request.jwt.claim.role', 'service_role', true);

do $rtdn$
declare
    first_result record;
    replay_result record;
    update_result record;
    v_subscription_id uuid;
    v_event_count integer;
begin
    select id into v_subscription_id
      from public.organization_subscriptions
     where provider = 'google_play'
       and provider_subscription_id = 'play-subscription:rtdn-test-digest';

    select * into first_result
      from public.apply_google_play_rtdn(
        'dingdang.rtdn.test',
        'play-subscription:rtdn-test-digest',
        'purchase-event:rtdn-active',
        'active',
        '2026-12-27T00:00:00Z',
        false,
        'rtdn-active-digest',
        '2026-11-27T10:00:00Z'
      );

    if first_result.subscription_id <> v_subscription_id
       or first_result.subscription_status <> 'active'
       or first_result.was_replayed then
        raise exception 'Unexpected first RTDN application result';
    end if;

    select * into replay_result
      from public.apply_google_play_rtdn(
        'dingdang.rtdn.test',
        'play-subscription:rtdn-test-digest',
        'purchase-event:rtdn-active',
        'active',
        '2026-12-27T00:00:00Z',
        false,
        'rtdn-active-digest',
        '2026-11-27T10:00:00Z'
      );

    if not replay_result.was_replayed
       or replay_result.subscription_id <> v_subscription_id then
        raise exception 'RTDN event replay was not idempotent';
    end if;

    select * into update_result
      from public.apply_google_play_rtdn(
        'dingdang.rtdn.test',
        'play-subscription:rtdn-test-digest',
        'purchase-event:rtdn-expired',
        'expired',
        '2026-11-27T00:00:00Z',
        false,
        'rtdn-expired-digest',
        '2026-11-27T11:00:00Z'
      );

    if update_result.was_replayed
       or update_result.subscription_status <> 'expired'
       or update_result.subscription_id <> v_subscription_id then
        raise exception 'RTDN lifecycle update did not update the bound subscription';
    end if;

    select count(*) into v_event_count
      from public.billing_provider_events
     where provider = 'google_play'
       and organization_id = '66666666-6666-4666-8666-666666666666';

    if v_event_count <> 2 then
        raise exception 'Expected two distinct RTDN state events, got %', v_event_count;
    end if;

end;
$rtdn$;

reset role;

do $rtdn_audit$
declare
    v_event_count integer;
begin
    select count(*) into v_event_count
      from public.audit_events
     where organization_id = '66666666-6666-4666-8666-666666666666'
       and actor_user_id is null
       and event_type = 'billing.subscription.changed'
       and details->>'source' = 'google_play_rtdn';
    if v_event_count <> 2 then
        raise exception 'Expected exactly two non-replayed RTDN audit events, got %', v_event_count;
    end if;
end;
$rtdn_audit$;

rollback;
