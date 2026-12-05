begin;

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

set local role service_role;
select set_config('request.jwt.claim.role', 'service_role', true);

do $lifecycle$
declare
    first_result record;
    replay_result record;
    update_result record;
    v_count integer;
begin
    select * into first_result
      from public.apply_google_play_subscription(
        '44444444-4444-4444-8444-444444444444',
        'dingdang.monthly.test',
        'play-subscription:stable-token-digest',
        'purchase-event:initial-active',
        'active',
        '2026-12-27T00:00:00Z',
        false,
        'payload-digest-active',
        'play-token:v1:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
      );

    if first_result.subscription_status <> 'active'
       or first_result.cancel_at_period_end
       or first_result.was_replayed then
        raise exception 'Unexpected first Google Play activation result: %', row_to_json(first_result);
    end if;

    if not exists (
        select 1
          from public.organization_subscriptions
         where id = first_result.subscription_id
           and provider_token_fingerprint =
               'play-token:v1:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
    ) then
        raise exception 'Verified Google Play token fingerprint was not persisted';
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
        'payload-digest-active',
        'play-token:v1:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
      );

    if not replay_result.was_replayed
       or replay_result.subscription_id <> first_result.subscription_id
       or replay_result.cancel_at_period_end then
        raise exception 'Google Play replay was not idempotent';
    end if;

    begin
        perform * from public.apply_google_play_subscription(
            '44444444-4444-4444-8444-444444444444',
            'dingdang.monthly.test',
            'play-subscription:stable-token-digest',
            'purchase-event:initial-active',
            'active',
            '2026-12-27T00:00:00Z',
            false,
            'payload-digest-active',
            'play-token:v1:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb'
        );
        raise exception 'A replay with a different token fingerprint was unexpectedly accepted';
    exception
        when unique_violation then null;
    end;

    select * into update_result
      from public.apply_google_play_subscription(
        '44444444-4444-4444-8444-444444444444',
        'dingdang.monthly.test',
        'play-subscription:stable-token-digest',
        'rtdn-event:later-canceled',
        'active',
        '2026-12-27T00:00:00Z',
        true,
        'payload-digest-canceled',
        'play-token:v1:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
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
            'payload-digest-cross-tenant',
            'play-token:v1:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
        );
        raise exception 'A purchase was unexpectedly reassigned across organizations';
    exception
        when unique_violation then null;
    end;

    begin
        perform * from public.apply_google_play_subscription(
            '44444444-4444-4444-8444-444444444444',
            'dingdang.monthly.test',
            'play-subscription:different-token',
            'purchase-event:duplicate-fingerprint',
            'active',
            '2026-12-27T00:00:00Z',
            false,
            'payload-digest-duplicate-fingerprint',
            'play-token:v1:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
        );
        raise exception 'Duplicate Google Play token fingerprint was unexpectedly accepted';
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

end;
$lifecycle$;

reset role;
rollback;
