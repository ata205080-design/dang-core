begin;

insert into auth.users (id)
values ('dddddddd-dddd-4ddd-8ddd-dddddddddddd')
on conflict (id) do nothing;

set local role authenticated;
select set_config('request.jwt.claim.sub', 'dddddddd-dddd-4ddd-8ddd-dddddddddddd', true);
select * from public.request_account_deletion();
reset role;
set local role service_role;
select set_config('request.jwt.claim.role', 'service_role', true);

do $lease_lifecycle$
declare
    c record;
    renewed timestamptz;
    stale_renewed timestamptz;
    retried boolean;
    current_token uuid;
begin
    select * into c from public.claim_account_deletion_request();
    if c.request_id is null then raise exception 'Expected a claim'; end if;

    renewed := public.renew_account_deletion_lease(c.request_id, c.lease_token);
    if renewed is null or renewed <= now() then raise exception 'Lease heartbeat failed'; end if;

    stale_renewed := public.renew_account_deletion_lease(c.request_id, gen_random_uuid());
    if stale_renewed is not null then raise exception 'Stale token renewed a lease'; end if;

    retried := public.retry_account_deletion_request(c.request_id, gen_random_uuid(), 'TRANSIENT_ERROR', true);
    if retried then raise exception 'Stale token scheduled a retry'; end if;

    retried := public.retry_account_deletion_request(c.request_id, c.lease_token, 'TRANSIENT_ERROR', true);
    if not retried then raise exception 'Current token could not schedule retry'; end if;

    if exists (select 1 from public.account_deletion_requests where id = c.request_id and (status <> 'requested' or lease_token is not null or lease_expires_at is not null or next_attempt_at <= now())) then
        raise exception 'Retry state or backoff is invalid';
    end if;

    update public.account_deletion_requests
       set next_attempt_at = now() - interval '1 second'
     where id = c.request_id;
    select * into c from public.claim_account_deletion_request();
    if c.request_id is null then raise exception 'Retry was not claimable after backoff'; end if;

    retried := public.retry_account_deletion_request(c.request_id, c.lease_token, 'NON_RETRYABLE', false);
    if not retried then raise exception 'Non-retryable failure was not recorded'; end if;
    if not exists (select 1 from public.account_deletion_requests where id = c.request_id and manual_review_required and lease_token is null) then
        raise exception 'Non-retryable failure did not enter manual review';
    end if;
    if not exists (select 1 from public.list_account_deletion_manual_review() where request_id = c.request_id and last_error_code = 'NON_RETRYABLE') then
        raise exception 'Manual review queue did not expose the failed request';
    end if;
end;
$lease_lifecycle$;

reset role;


-- Retryable failures are bounded: the fifth claim is routed to manual review.
reset role;
insert into auth.users (id)
values ('eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee')
on conflict (id) do nothing;
set local role authenticated;
select set_config('request.jwt.claim.sub', 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee', true);
select * from public.request_account_deletion();
reset role;
set local role service_role;

do $retry_ceiling$
declare
    c record;
    attempt integer;
    recorded boolean;
begin
    for attempt in 1..5 loop
        select * into c from public.claim_account_deletion_request();
        if c.request_id is null or c.attempt_count <> attempt then
            raise exception 'Expected deletion claim attempt %, got %', attempt, c.attempt_count;
        end if;
        recorded := public.retry_account_deletion_request(
            c.request_id, c.lease_token, 'TRANSIENT_FAILURE', true
        );
        if not recorded then
            raise exception 'Current lease could not record retryable failure';
        end if;
        if attempt < 5 then
            update public.account_deletion_requests
               set next_attempt_at = now() - interval '1 second'
             where id = c.request_id;
        end if;
    end loop;

    if not exists (
        select 1 from public.account_deletion_requests
         where id = c.request_id
           and attempt_count = 5
           and manual_review_required = true
           and lease_token is null
           and lease_expires_at is null
    ) then
        raise exception 'Retry ceiling did not route request to manual review';
    end if;
    if exists (select 1 from public.claim_account_deletion_request()) then
        raise exception 'Manual-review request was automatically claimed';
    end if;
end;
$retry_ceiling$;

reset role;

rollback;
