begin;

insert into public.organizations (id)
values
 ('77777777-7777-4777-8777-777777777777'),
 ('88888888-8888-4888-8888-888888888888');

insert into public.billing_plans (
    code, name, currency, interval, price_minor, is_active, google_play_product_id
) values
 ('play-replacement-old', 'Play Replacement Old', 'EUR', 'month', 500, true, 'play.old'),
 ('play-replacement-new', 'Play Replacement New', 'EUR', 'month', 900, true, 'play.new');

insert into public.organization_subscriptions (
    organization_id, plan_id, provider, provider_subscription_id, status,
    currency, current_period_start, current_period_end, provider_token_fingerprint
)
select
    '77777777-7777-4777-8777-777777777777', p.id, 'google_play',
    'play-subscription:old-immediate', 'active', p.currency, now(),
    '2026-12-20T00:00:00Z',
    'play-token:v1:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
from public.billing_plans p where p.code = 'play-replacement-old';

insert into public.organization_subscriptions (
    organization_id, plan_id, provider, provider_subscription_id, status,
    currency, current_period_start, current_period_end, provider_token_fingerprint
)
select
    '88888888-8888-4888-8888-888888888888', p.id, 'google_play',
    'play-subscription:old-deferred', 'active', p.currency, now(),
    '2026-12-21T00:00:00Z',
    'play-token:v1:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb'
from public.billing_plans p where p.code = 'play-replacement-old';

set local role service_role;
select set_config('request.jwt.claim.role', 'service_role', true);

do $replacement$
declare
    immediate_result record;
    replay_result record;
    deferred_result record;
    old_status text;
    old_cancel boolean;
    successor_status text;
    successor_plan text;
    successor_count integer;
begin
    select * into immediate_result
      from public.apply_google_play_subscription_replacement(
        '77777777-7777-4777-8777-777777777777',
        'play-token:v1:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
        'play.new',
        'play-subscription:new-immediate',
        'rtdn-replacement:immediate',
        'active',
        '2027-01-20T00:00:00Z',
        false,
        'immediate-payload-digest',
        'play-token:v1:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc',
        '2026-12-05T12:00:00Z',
        false,
        '2026-12-20T00:00:00Z'
      );

    select status, cancel_at_period_end into old_status, old_cancel
      from public.organization_subscriptions
     where id = immediate_result.predecessor_subscription_id;

    select s.status, p.google_play_product_id
      into successor_status, successor_plan
      from public.organization_subscriptions s
      join public.billing_plans p on p.id = s.plan_id
     where s.id = immediate_result.subscription_id;

    if old_status <> 'canceled' or old_cancel
       or successor_status <> 'active' or successor_plan <> 'play.new'
       or immediate_result.was_replayed then
        raise exception 'Immediate replacement was not applied atomically';
    end if;

    select * into replay_result
      from public.apply_google_play_subscription_replacement(
        '77777777-7777-4777-8777-777777777777',
        'play-token:v1:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
        'play.new',
        'play-subscription:new-immediate',
        'rtdn-replacement:immediate',
        'active',
        '2027-01-20T00:00:00Z',
        false,
        'immediate-payload-digest',
        'play-token:v1:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc',
        '2026-12-05T12:00:00Z',
        false,
        '2026-12-20T00:00:00Z'
      );

    if not replay_result.was_replayed
       or replay_result.subscription_id <> immediate_result.subscription_id then
        raise exception 'Google Play replacement replay was not idempotent';
    end if;

    -- A distinct Pub/Sub message for the same predecessor must not create
    -- a second successor. The failed RPC is isolated in a subtransaction.
    begin
        perform * from public.apply_google_play_subscription_replacement(
            '77777777-7777-4777-8777-777777777777',
            'play-token:v1:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
            'play.new',
            'play-subscription:second-successor',
            'rtdn-replacement:immediate-second-message',
            'active',
            '2027-02-20T00:00:00Z',
            false,
            'immediate-second-payload-digest',
            'play-token:v1:eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee',
            '2026-12-05T12:02:00Z',
            false,
            '2026-12-20T00:00:00Z'
        );
        raise exception 'A second successor for one predecessor was accepted';
    exception
        when unique_violation then
            null;
        when others then
            if sqlerrm = 'A second successor for one predecessor was accepted' then
                raise;
            end if;
            if sqlerrm <> 'Google Play predecessor already has a successor' then
                raise;
            end if;
    end;

    select count(*) into successor_count
      from public.organization_subscriptions
     where provider = 'google_play'
       and organization_id = '77777777-7777-4777-8777-777777777777'
       and provider_token_fingerprint in (
           'play-token:v1:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc',
           'play-token:v1:eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee'
       );
    if successor_count <> 1 then
        raise exception 'Concurrent/distinct replacement created an unexpected successor count: %', successor_count;
    end if;

    select * into deferred_result
      from public.apply_google_play_subscription_replacement(
        '88888888-8888-4888-8888-888888888888',
        'play-token:v1:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb',
        'play.new',
        'play-subscription:new-deferred',
        'rtdn-replacement:deferred',
        'pending',
        '2026-12-21T00:00:00Z',
        false,
        'deferred-payload-digest',
        'play-token:v1:dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd',
        '2026-12-05T12:01:00Z',
        true,
        '2026-12-21T00:00:00Z'
      );

    select status, cancel_at_period_end into old_status, old_cancel
      from public.organization_subscriptions
     where id = deferred_result.predecessor_subscription_id;

    select s.status, p.google_play_product_id
      into successor_status, successor_plan
      from public.organization_subscriptions s
      join public.billing_plans p on p.id = s.plan_id
     where s.id = deferred_result.subscription_id;

    if old_status <> 'active' or not old_cancel
       or successor_status <> 'pending' or successor_plan <> 'play.new'
       or deferred_result.was_replayed then
        raise exception 'Deferred replacement did not preserve old entitlement';
    end if;

    if not exists (
        select 1 from public.organization_subscriptions
         where id = deferred_result.subscription_id
           and current_period_end = '2026-12-21T00:00:00Z'
    ) then
        raise exception 'Deferred successor was not staged through predecessor expiry';
    end if;
end;
$replacement$;

reset role;
rollback;
