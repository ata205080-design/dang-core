begin;

create function public.test_fail_google_play_billing_audit()
returns trigger language plpgsql as $trigger$
begin
    if new.event_type in ('billing.purchase.verified', 'billing.subscription.changed')
       and current_setting('test.fail_google_play_billing_audit', true) = 'on' then
        raise exception 'intentional Google Play billing audit failure';
    end if;
    return new;
end;
$trigger$;
create trigger test_fail_google_play_billing_audit
    before insert on public.audit_events
    for each row execute function public.test_fail_google_play_billing_audit();

insert into public.organizations (id)
values
    ('44444444-4444-4444-8444-444444444444'),
    ('55555555-5555-4555-8555-555555555555');

insert into auth.users (id)
values ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb')
on conflict (id) do nothing;

create table public.billing_play_test_memberships (
    user_id uuid not null,
    organization_id uuid not null
);

-- The production billing RPC requires an active owner/admin membership.
-- Keep this isolated fixture table minimal and explicit for disposable CI.
create table if not exists public.organization_members (
    organization_id uuid not null,
    user_id uuid not null,
    role text not null,
    status text not null,
    primary key (organization_id, user_id)
);

insert into public.organization_members (organization_id, user_id, role, status)
values
    ('44444444-4444-4444-8444-444444444444',
     'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', 'owner', 'active'),
    ('55555555-5555-4555-8555-555555555555',
     'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', 'admin', 'active')
on conflict (organization_id, user_id) do update
set role = excluded.role, status = excluded.status;

insert into public.billing_play_test_memberships (user_id, organization_id)
values
    ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', '44444444-4444-4444-8444-444444444444'),
    ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', '55555555-5555-4555-8555-555555555555');

create or replace function private.is_org_member(p_org_id uuid)
returns boolean
language sql
stable
security definer
set search_path = pg_catalog, public, auth
as $function$
    select exists (
        select 1
          from public.billing_play_test_memberships m
         where m.user_id = auth.uid()
           and m.organization_id = p_org_id
    );
$function$;

insert into public.billing_plans (
    code, name, currency, interval, price_minor, is_active, google_play_product_id
)
values (
    'google-play-lifecycle-test',
    'Google Play Lifecycle Test',
    'EUR',
    'month',
    999,
    true,
    'dingdang.monthly.test'
);

insert into auth.users (id)
values ('cccccccc-cccc-4ccc-8ccc-cccccccccccc')
on conflict (id) do nothing;

insert into public.organization_members (organization_id, user_id, role, status)
values (
    '44444444-4444-4444-8444-444444444444',
    'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
    'manager',
    'active'
)
on conflict (organization_id, user_id) do update
set role = excluded.role, status = excluded.status;

set local role authenticated;
select set_config('request.jwt.claim.sub', 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', true);

do $lifecycle$
declare
    first_result record;
    replay_result record;
    update_result record;
    v_count integer;
begin
    begin
        perform set_config('test.fail_google_play_billing_audit', 'on', true);
        perform * from public.apply_google_play_subscription(
            '44444444-4444-4444-8444-444444444444',
            'dingdang.monthly.test',
            'play-subscription:billing-audit-rollback',
            'purchase-event:audit-rollback',
            'active',
            '2026-12-27T00:00:00Z',
            false,
            'payload-digest-audit-rollback'
        );
        raise exception 'expected transactional billing audit failure';
    exception when others then
        if sqlerrm <> 'intentional Google Play billing audit failure' then
            raise exception 'unexpected billing audit failure: %', sqlerrm;
        end if;
    end;
    perform set_config('test.fail_google_play_billing_audit', 'off', true);

    if exists (
        select 1 from public.organization_subscriptions
         where provider = 'google_play'
           and provider_subscription_id = 'play-subscription:billing-audit-rollback'
    ) or exists (
        select 1 from public.billing_provider_events
         where provider = 'google_play'
           and provider_event_id = 'purchase-event:audit-rollback'
    ) then
        raise exception 'Google Play billing state survived failed audit append';
    end if;

    select * into first_result
      from public.apply_google_play_subscription(
        '44444444-4444-4444-8444-444444444444',
        'dingdang.monthly.test',
        'play-subscription:stable-token-digest',
        'purchase-event:initial-active',
        'active',
        '2026-12-27T00:00:00Z',
        false,
        'payload-digest-active'
      );

    if first_result.subscription_status <> 'active'
       or first_result.cancel_at_period_end
       or first_result.was_replayed then
        raise exception 'Unexpected first Google Play activation result: %', row_to_json(first_result);
    end if;

    select * into replay_result
      from public.apply_google_play_subscription(
        '44444444-4444-4444-8444-444444444444',
        'dingdang.monthly.test',
        'play-subscription:stable-token-digest',
        'purchase-event:initial-active',
        'active',
        '2026-12-27T00:00:00Z',
        false,
        'payload-digest-active'
      );

    if not replay_result.was_replayed
       or replay_result.subscription_id <> first_result.subscription_id
       or replay_result.cancel_at_period_end then
        raise exception 'Google Play replay was not idempotent';
    end if;

    select * into update_result
      from public.apply_google_play_subscription(
        '44444444-4444-4444-8444-444444444444',
        'dingdang.monthly.test',
        'play-subscription:stable-token-digest',
        'rtdn-event:later-canceled',
        'active',
        '2026-12-27T00:00:00Z',
        true,
        'payload-digest-canceled'
      );

    if update_result.was_replayed
       or update_result.subscription_status <> 'active'
       or not update_result.cancel_at_period_end
       or update_result.subscription_id <> first_result.subscription_id then
        raise exception 'Google Play cancellation-at-period-end was not persisted';
    end if;

    begin
        perform * from public.apply_google_play_subscription(
            '55555555-5555-4555-8555-555555555555',
            'dingdang.monthly.test',
            'play-subscription:stable-token-digest',
            'purchase-event:cross-tenant',
            'active',
            '2026-12-27T00:00:00Z',
            false,
            'payload-digest-cross-tenant'
        );
        raise exception 'A purchase was unexpectedly reassigned across organizations';
    exception
        when unique_violation then null;
    end;

    select count(*) into v_count
      from public.organization_subscriptions
     where provider = 'google_play'
       and provider_subscription_id = 'play-subscription:stable-token-digest';

    if v_count <> 1 then
        raise exception 'Expected one tenant-bound Google Play subscription, got %', v_count;
    end if;

    select count(*) into v_count
      from public.audit_events
     where organization_id = '44444444-4444-4444-8444-444444444444'
       and actor_user_id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
       and event_type = 'billing.purchase.verified';
    if v_count <> 2 then
        raise exception 'Expected exactly two non-replayed purchase verification audit events, got %', v_count;
    end if;

    select count(*) into v_count
      from public.audit_events
     where organization_id = '44444444-4444-4444-8444-444444444444'
       and actor_user_id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
       and event_type = 'billing.subscription.changed';
    if v_count <> 2 then
        raise exception 'Expected exactly two non-replayed subscription change audit events, got %', v_count;
    end if;

    perform set_config(
        'request.jwt.claim.sub',
        'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
        true
    );
    begin
        perform public.apply_google_play_subscription(
            '44444444-4444-4444-8444-444444444444',
            'dingdang.monthly.test',
            'play-subscription:manager-attempt',
            'purchase-event:manager-attempt',
            'active',
            '2026-12-27T00:00:00Z',
            false,
            'payload-digest-manager'
        );
        raise exception 'A manager unexpectedly activated a Google Play subscription';
    exception
        when insufficient_privilege then null;
    end;
end;
$lifecycle$;

reset role;
drop trigger test_fail_google_play_billing_audit on public.audit_events;
rollback;
