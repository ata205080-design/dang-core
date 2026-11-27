begin;

insert into auth.users (id)
values ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa')
on conflict (id) do nothing;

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
