begin;

insert into public.organizations (id)
values ('77777777-7777-4777-8777-777777777777');

insert into public.billing_plans (
    code, name, currency, interval, price_minor, is_active, google_play_product_id
) values (
    'rtdn-ordering-test', 'RTDN ordering test', 'EUR', 'month', 100, true,
    'dingdang.rtdn.ordering.test'
);

insert into public.organization_subscriptions (
    organization_id, plan_id, provider, provider_subscription_id, status,
    currency, current_period_start, current_period_end
)
select
    '77777777-7777-4777-8777-777777777777', id, 'google_play',
    token.provider_subscription_id, 'active', 'EUR', now(),
    '2027-01-01T00:00:00Z'
from public.billing_plans
cross join (values
    ('play-subscription:rtdn-ordering-test'),
    ('play-subscription:rtdn-revocation-test')
) as token(provider_subscription_id)
where code = 'rtdn-ordering-test';

set local role service_role;
select set_config('request.jwt.claim.role', 'service_role', true);

do $test$
declare
    v_result record;
    v_subscription public.organization_subscriptions%rowtype;
begin
    -- Normal lifecycle: apply ACTIVE, ignore stale EXPIRED, then apply EXPIRED.
    select * into v_result from public.apply_google_play_rtdn(
        'dingdang.rtdn.ordering.test', 'play-subscription:rtdn-ordering-test',
        'rtdn:new-active', 'active', '2027-01-01T00:00:00Z', false,
        'digest-new-active', '2026-12-28T10:00:00Z'
    );
    if v_result.was_replayed or v_result.subscription_status <> 'active' then
        raise exception 'Expected first active event to be applied';
    end if;

    -- Voluntary auto-renew cancellation is ACTIVE + cancel_at_period_end=true.
    select * into v_result from public.apply_google_play_rtdn(
        'dingdang.rtdn.ordering.test', 'play-subscription:rtdn-ordering-test',
        'rtdn:auto-renew-disabled', 'active', '2027-01-01T00:00:00Z', true,
        'digest-auto-renew-disabled', '2026-12-28T10:30:00Z'
    );
    if v_result.was_replayed or v_result.subscription_status <> 'active' then
        raise exception 'Auto-renew cancellation removed the current entitlement';
    end if;

    -- SUBSCRIPTION_RESTARTED before expiry restores auto-renew on the same token.
    select * into v_result from public.apply_google_play_rtdn(
        'dingdang.rtdn.ordering.test', 'play-subscription:rtdn-ordering-test',
        'rtdn:auto-renew-restarted', 'active', '2027-01-01T00:00:00Z', false,
        'digest-auto-renew-restarted', '2026-12-28T10:40:00Z'
    );
    if v_result.was_replayed or v_result.subscription_status <> 'active' then
        raise exception 'Subscription restart before expiry was incorrectly blocked';
    end if;

    select * into v_result from public.apply_google_play_rtdn(
        'dingdang.rtdn.ordering.test', 'play-subscription:rtdn-ordering-test',
        'rtdn:stale-expired', 'expired', '2026-11-01T00:00:00Z', false,
        'digest-stale-expired', '2026-12-27T10:00:00Z'
    );
    if not v_result.was_replayed or v_result.subscription_status <> 'active' then
        raise exception 'Stale terminal event changed the active subscription';
    end if;

    select * into v_result from public.apply_google_play_rtdn(
        'dingdang.rtdn.ordering.test', 'play-subscription:rtdn-ordering-test',
        'rtdn:new-expired', 'expired', '2026-12-28T00:00:00Z', false,
        'digest-new-expired', '2026-12-29T10:00:00Z'
    );
    if v_result.was_replayed or v_result.subscription_status <> 'expired' then
        raise exception 'Expected newer terminal event to be applied';
    end if;

    -- Even a newer contradictory ACTIVE snapshot cannot resurrect an expired token.
    select * into v_result from public.apply_google_play_rtdn(
        'dingdang.rtdn.ordering.test', 'play-subscription:rtdn-ordering-test',
        'rtdn:active-after-expiry', 'active', '2027-02-01T00:00:00Z', false,
        'digest-active-after-expiry', '2026-12-30T12:00:00Z'
    );
    if not v_result.was_replayed or v_result.subscription_status <> 'expired' then
        raise exception 'A later ACTIVE event resurrected an expired subscription';
    end if;

    -- Older ACTIVE event is also rejected by the event ordering clock.
    select * into v_result from public.apply_google_play_rtdn(
        'dingdang.rtdn.ordering.test', 'play-subscription:rtdn-ordering-test',
        'rtdn:stale-active', 'active', '2027-02-01T00:00:00Z', false,
        'digest-stale-active', '2026-12-28T12:00:00Z'
    );
    if not v_result.was_replayed or v_result.subscription_status <> 'expired' then
        raise exception 'Stale active event re-granted expired subscription';
    end if;

    select * into v_subscription
      from public.organization_subscriptions
     where provider = 'google_play'
       and provider_subscription_id = 'play-subscription:rtdn-ordering-test';
    if v_subscription.status <> 'expired'
       or v_subscription.provider_state_event_at <> '2026-12-29T10:00:00Z'::timestamptz then
        raise exception 'Expired subscription state clock did not preserve the terminal event';
    end if;

    -- Separate purchase token: canonical REVOKED maps to canceled and is terminal.
    begin
        perform * from public.apply_google_play_rtdn(
            'dingdang.rtdn.ordering.test', 'play-subscription:rtdn-revocation-test',
            'rtdn:legacy-cancelled-spelling', 'cancelled',
            '2027-01-01T00:00:00Z', false,
            'digest-legacy-cancelled', '2026-12-30T09:00:00Z'
        );
        raise exception 'Legacy cancelled spelling unexpectedly accepted';
    exception
        when sqlstate '22023' then null;
    end;

    select * into v_result from public.apply_google_play_rtdn(
        'dingdang.rtdn.ordering.test', 'play-subscription:rtdn-revocation-test',
        'rtdn:new-canceled', 'canceled', '2027-01-01T00:00:00Z', false,
        'digest-new-canceled', '2026-12-30T10:00:00Z'
    );
    if v_result.was_replayed or v_result.subscription_status <> 'canceled' then
        raise exception 'Canonical canceled status was not applied';
    end if;

    select * into v_subscription
      from public.organization_subscriptions
     where provider = 'google_play'
       and provider_subscription_id = 'play-subscription:rtdn-revocation-test';
    if v_subscription.status <> 'canceled'
       or v_subscription.provider_state_event_at <> '2026-12-30T10:00:00Z'::timestamptz then
        raise exception 'Canonical canceled status or event clock was not persisted';
    end if;

    -- A later contradictory ACTIVE snapshot must not resurrect a revoked purchase token.
    select * into v_result from public.apply_google_play_rtdn(
        'dingdang.rtdn.ordering.test', 'play-subscription:rtdn-revocation-test',
        'rtdn:active-after-revocation', 'active',
        '2027-02-01T00:00:00Z', false,
        'digest-active-after-revocation', '2026-12-31T10:00:00Z'
    );
    if not v_result.was_replayed or v_result.subscription_status <> 'canceled' then
        raise exception 'A later ACTIVE event resurrected a revoked subscription';
    end if;

    select * into v_subscription
      from public.organization_subscriptions
     where provider = 'google_play'
       and provider_subscription_id = 'play-subscription:rtdn-revocation-test';
    if v_subscription.status <> 'canceled'
       or v_subscription.cancel_at_period_end is not false then
        raise exception 'Revoked subscription did not remain terminal';
    end if;
end;
$test$;

rollback;
