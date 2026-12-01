begin;

insert into auth.users (id) values
 ('11111111-1111-4111-8111-111111111111'),
 ('22222222-2222-4222-8222-222222222222'),
 ('33333333-3333-4333-8333-333333333333'),
 ('44444444-4444-4444-8444-444444444444')
on conflict (id) do nothing;

insert into public.organizations (id, created_by) values
 ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', '11111111-1111-4111-8111-111111111111'),
 ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', '33333333-3333-4333-8333-333333333333'),
 ('cccccccc-cccc-4ccc-8ccc-cccccccccccc', '33333333-3333-4333-8333-333333333333'),
 ('dddddddd-dddd-4ddd-8ddd-dddddddddddd', '33333333-3333-4333-8333-333333333333'),
 ('ffffffff-ffff-4fff-8fff-ffffffffffff', '33333333-3333-4333-8333-333333333333');

insert into public.organization_members (organization_id, user_id, role, status) values
 ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', '11111111-1111-4111-8111-111111111111', 'owner', 'active'),
 ('dddddddd-dddd-4ddd-8ddd-dddddddddddd', '22222222-2222-4222-8222-222222222222', 'owner', 'active'),
 ('dddddddd-dddd-4ddd-8ddd-dddddddddddd', '33333333-3333-4333-8333-333333333333', 'owner', 'active'),
 ('ffffffff-ffff-4fff-8fff-ffffffffffff', '11111111-1111-4111-8111-111111111111', 'owner', 'suspended');

insert into public.conversations (id, user_id, organization_id) values
 ('eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee', '11111111-1111-4111-8111-111111111111', 'cccccccc-cccc-4ccc-8ccc-cccccccccccc');

insert into storage.buckets (id, name, public) values
 ('deletion-preflight', 'deletion-preflight', false)
on conflict (id) do nothing;
insert into storage.objects (bucket_id, name, owner_id) values
 ('deletion-preflight', 'owned-by-user-one.txt', '11111111-1111-4111-8111-111111111111');

set local role service_role;
select set_config('request.jwt.claim.role', 'service_role', true);
do $preflight$
declare
    blocked jsonb;
    clear_owner jsonb;
    clear_user jsonb;
begin
    blocked := public.inspect_account_deletion_preconditions('11111111-1111-4111-8111-111111111111');
    if blocked->>'can_finalize' <> 'false' then
        raise exception 'Expected user one to be blocked';
    end if;
    if not (blocked->'blockers' @> '[{"code":"ORGANIZATION_CREATOR_TRANSFER_REQUIRED"}]'::jsonb) then
        raise exception 'Creator transfer blocker missing: %', blocked;
    end if;
    if not (blocked->'blockers' @> '[{"code":"ORGANIZATION_LAST_OWNER_TRANSFER_REQUIRED"}]'::jsonb) then
        raise exception 'Last owner blocker missing: %', blocked;
    end if;
    if not exists (
        select 1 from jsonb_array_elements(blocked->'blockers') b
         where b->>'code' = 'ORGANIZATION_LAST_OWNER_TRANSFER_REQUIRED'
           and (b->>'count')::integer = 2
    ) then
        raise exception 'Suspended sole owner was not included in the blocker count: %', blocked;
    end if;
    if not (blocked->'blockers' @> '[{"code":"ORGANIZATION_CONVERSATION_HANDOFF_REQUIRED"}]'::jsonb) then
        raise exception 'Organization conversation blocker missing: %', blocked;
    end if;
    if not (blocked->'blockers' @> '[{"code":"USER_STORAGE_OBJECT_HANDOFF_REQUIRED"}]'::jsonb) then
        raise exception 'Storage ownership blocker missing: %', blocked;
    end if;

    clear_owner := public.inspect_account_deletion_preconditions('22222222-2222-4222-8222-222222222222');
    if clear_owner->>'can_finalize' <> 'true' then
        raise exception 'Owner with another active owner should not be blocked: %', clear_owner;
    end if;

    clear_user := public.inspect_account_deletion_preconditions('44444444-4444-4444-8444-444444444444');
    if clear_user->>'can_finalize' <> 'true' or clear_user->'blockers' <> '[]'::jsonb then
        raise exception 'Clean user should pass preflight: %', clear_user;
    end if;

    insert into storage.objects (bucket_id, name, owner_id)
    values ('deletion-preflight', 'unknown-owner.txt', null);
    clear_user := public.inspect_account_deletion_preconditions('44444444-4444-4444-8444-444444444444');
    if clear_user->>'can_finalize' <> 'false'
       or not (clear_user->'blockers' @> '[{"code":"STORAGE_OBJECT_OWNERSHIP_UNVERIFIED"}]'::jsonb) then
        raise exception 'Unowned Storage object must block deletion: %', clear_user;
    end if;
    delete from storage.objects where name = 'unknown-owner.txt';
end;
$preflight$;

reset role;
rollback;
