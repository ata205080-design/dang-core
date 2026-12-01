begin;

insert into auth.users (id)
values
    ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'),
    ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb')
on conflict (id) do nothing;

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

rollback;
