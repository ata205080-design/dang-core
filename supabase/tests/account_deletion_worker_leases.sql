begin;

insert into auth.users (id)
values ('cccccccc-cccc-4ccc-8ccc-cccccccccccc')
on conflict (id) do nothing;

-- Create a request using the same authenticated RPC available to end users.
set local role authenticated;
select set_config('request.jwt.claim.sub', 'cccccccc-cccc-4ccc-8ccc-cccccccccccc', true);
select * from public.request_account_deletion();

do $authenticated_denied$
begin
    begin
        perform * from public.claim_account_deletion_request();
        raise exception 'Authenticated role must not claim deletion work';
    exception
        when insufficient_privilege then null;
    end;
end;
$authenticated_denied$;

reset role;
set local role service_role;
select set_config('request.jwt.claim.role', 'service_role', true);

do $claim_contract$
declare
    first_claim record;
    empty_claim record;
    recovered_claim record;
begin
    select * into first_claim from public.claim_account_deletion_request();
    if first_claim.request_id is null
       or first_claim.user_id <> 'cccccccc-cccc-4ccc-8ccc-cccccccccccc'
       or first_claim.lease_token is null
       or first_claim.attempt_count <> 1
       or first_claim.lease_expires_at <= now() then
        raise exception 'Initial account deletion lease is invalid';
    end if;

    select * into empty_claim from public.claim_account_deletion_request();
    if empty_claim.request_id is not null then
        raise exception 'A live lease was claimed more than once';
    end if;

    update public.account_deletion_requests
       set lease_expires_at = now() - interval '1 second'
     where id = first_claim.request_id;

    select * into recovered_claim from public.claim_account_deletion_request();
    if recovered_claim.request_id <> first_claim.request_id
       or recovered_claim.lease_token = first_claim.lease_token
       or recovered_claim.attempt_count <> 2
       or recovered_claim.lease_expires_at <= now() then
        raise exception 'Expired account deletion lease was not safely recovered';
    end if;
end;
$claim_contract$;

reset role;
rollback;
