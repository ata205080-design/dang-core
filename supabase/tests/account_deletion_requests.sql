begin;

insert into auth.users (id)
values
    ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'),
    ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb')
on conflict (id) do nothing;

insert into public.organizations (id, created_by)
values ('aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa', 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa');
insert into public.organization_members (organization_id, user_id, role, status)
values ('aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa','aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa','owner','active');

create function public.test_fail_privacy_deletion_audit()
returns trigger language plpgsql as $trigger$
begin
    if new.event_type in ('privacy.deletion.requested', 'privacy.deletion.completed')
       and current_setting('test.fail_privacy_deletion_audit', true) = 'on' then
        raise exception 'intentional privacy deletion audit failure';
    end if;
    return new;
end;
$trigger$;
create trigger test_fail_privacy_deletion_audit
    before insert on public.audit_events
    for each row execute function public.test_fail_privacy_deletion_audit();

set local role authenticated;
select set_config(
    'request.jwt.claim.sub',
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    true
);

do $deletion$
declare
    first_request record;
    duplicate_request record;
    visible_request record;
begin
    begin
        perform set_config('test.fail_privacy_deletion_audit', 'on', true);
        perform public.request_account_deletion();
        raise exception 'expected transactional privacy request audit failure';
    exception when others then
        if sqlerrm <> 'intentional privacy deletion audit failure' then
            raise exception 'unexpected privacy audit failure: %', sqlerrm;
        end if;
    end;
    perform set_config('test.fail_privacy_deletion_audit', 'off', true);
    if exists (select 1 from public.account_deletion_requests where user_id = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa') then
        raise exception 'deletion request survived failed audit append';
    end if;
    select * into first_request from public.request_account_deletion();
    select * into duplicate_request from public.request_account_deletion();

    if first_request.request_id is null
       or duplicate_request.request_id <> first_request.request_id
       or duplicate_request.was_existing is not true then
        raise exception 'Account deletion request is not idempotent';
    end if;

    select * into visible_request from public.get_account_deletion_request();
    if visible_request.request_id <> first_request.request_id then
        raise exception 'User cannot read their own deletion request';
    end if;
    if (select count(*) from public.audit_events
         where organization_id = 'aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa'
           and actor_user_id = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
           and event_type = 'privacy.deletion.requested'
           and target_id = first_request.request_id::text) <> 1 then
        raise exception 'Deletion request was not audited exactly once';
    end if;

    perform set_config(
        'request.jwt.claim.sub',
        'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
        true
    );
    select * into visible_request from public.get_account_deletion_request();
    if visible_request.request_id is not null then
        raise exception 'Account deletion request leaked across users';
    end if;
end;
$deletion$;


set local role authenticated;
select set_config(
    'request.jwt.claim.sub',
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    true
);

do $direct_insert$
begin
    begin
        insert into public.account_deletion_requests (user_id)
        values ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa');
        raise exception 'Authenticated users must not insert deletion requests directly';
    exception
        when insufficient_privilege then
            null;
    end;
end;
$direct_insert$;

reset role;
drop trigger test_fail_privacy_deletion_audit on public.audit_events;
rollback;
