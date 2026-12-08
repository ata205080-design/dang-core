begin;

insert into auth.users (id) values
    ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'),
    ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb')
on conflict (id) do nothing;
insert into public.organizations (id, created_by)
values ('aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa', 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa');

create function public.test_fail_membership_audit_insert()
returns trigger language plpgsql as $trigger$
begin
    if new.event_type = 'organization.permission.changed'
       and current_setting('test.fail_membership_audit', true) = 'on' then
        raise exception 'Membership permission audit failure';
    end if;
    return new;
end;
$trigger$;
create trigger test_fail_membership_audit_insert
    before insert on public.audit_events
    for each row execute function public.test_fail_membership_audit_insert();


set local role authenticated;
select set_config('request.jwt.claim.sub', 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', true);

do $membership_audit$
declare
    v_count integer;
begin
    insert into public.organization_members (organization_id, user_id, role, status)
    values (
        'aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa',
        'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
        'viewer',
        'active'
    );

    if not exists (
        select 1 from public.audit_events
         where organization_id = 'aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa'
           and actor_user_id = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
           and event_type = 'organization.permission.changed'
           and target_type = 'user'
           and target_id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
           and details->>'new_role' = 'viewer'
           and details->>'status' = 'active'
    ) then
        raise exception 'Membership creation was not audited';
    end if;

    update public.organization_members
       set role = 'operator', status = 'suspended'
     where organization_id = 'aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa'
       and user_id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';

    if not exists (
        select 1 from public.audit_events
         where organization_id = 'aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa'
           and event_type = 'organization.permission.changed'
           and target_id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
           and details->>'previous_role' = 'viewer'
           and details->>'new_role' = 'operator'
           and details->>'status' = 'suspended'
    ) then
        raise exception 'Membership permission update was not audited';
    end if;

    perform set_config('test.fail_membership_audit', 'on', true);
    begin
        update public.organization_members set role = 'admin'
         where organization_id = 'aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa'
           and user_id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
        raise exception 'expected transactional membership audit failure';
    exception when others then
        if sqlerrm <> 'Membership permission audit failure' then
            raise;
        end if;
    end;
    perform set_config('test.fail_membership_audit', 'off', true);

    if (select role from public.organization_members
         where organization_id = 'aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa'
           and user_id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb') <> 'operator' then
        raise exception 'Membership mutation survived failed audit append';
    end if;

    delete from public.organization_members
     where organization_id = 'aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa'
       and user_id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';

    if not exists (
        select 1 from public.audit_events
         where organization_id = 'aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa'
           and event_type = 'organization.permission.changed'
           and target_id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
           and details->>'previous_role' = 'operator'
           and details->>'status' = 'removed'
    ) then
        raise exception 'Membership removal was not audited';
    end if;

    select count(*) into v_count from public.audit_events
     where organization_id = 'aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa'
       and event_type = 'organization.permission.changed';
    if v_count <> 3 then
        raise exception 'Expected exactly three membership audit events, got %', v_count;
    end if;
end;
$membership_audit$;

reset role;
drop trigger test_fail_membership_audit_insert on public.audit_events;
rollback;
