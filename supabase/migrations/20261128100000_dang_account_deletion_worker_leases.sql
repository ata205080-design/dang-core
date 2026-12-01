begin;

-- Additive worker metadata. No customer data is deleted by this migration.
alter table public.account_deletion_requests
    add column if not exists attempt_count integer not null default 0,
    add column if not exists lease_token uuid,
    add column if not exists lease_expires_at timestamptz,
    add column if not exists next_attempt_at timestamptz not null default now(),
    add column if not exists last_error_code text;

alter table public.account_deletion_requests
    add constraint account_deletion_requests_attempt_count_nonnegative
        check (attempt_count >= 0),
    add constraint account_deletion_requests_last_error_code_length
        check (last_error_code is null or length(last_error_code) <= 64);

-- Requests already marked processing before leases existed become immediately
-- reclaimable by the first worker deployment.
update public.account_deletion_requests
   set lease_expires_at = coalesce(lease_expires_at, now())
 where status = 'processing'
   and lease_expires_at is null;

create index account_deletion_requests_claimable_idx
    on public.account_deletion_requests (next_attempt_at, requested_at)
    where status = 'requested';

create index account_deletion_requests_expired_lease_idx
    on public.account_deletion_requests (lease_expires_at, requested_at)
    where status = 'processing';

create or replace function public.claim_account_deletion_request()
returns table (
    request_id uuid,
    user_id uuid,
    lease_token uuid,
    lease_expires_at timestamptz,
    attempt_count integer
)
language plpgsql
security definer
set search_path = pg_catalog, public, auth
as $function$
declare
    v_request public.account_deletion_requests%rowtype;
    v_lease_token uuid;
begin
    if auth.role() <> 'service_role' then
        raise exception 'Service role is required'
            using errcode = '42501';
    end if;

    select r.* into v_request
      from public.account_deletion_requests as r
     where r.user_id is not null
       and r.attempt_count < 5
       and (
            (r.status = 'requested' and r.next_attempt_at <= now())
            or (r.status = 'processing' and r.lease_expires_at <= now())
       )
     order by r.next_attempt_at asc, r.requested_at asc
     limit 1
     for update skip locked;

    if not found then
        return;
    end if;

    v_lease_token := gen_random_uuid();

    update public.account_deletion_requests as r
       set status = 'processing',
           lease_token = v_lease_token,
           lease_expires_at = now() + interval '5 minutes',
           attempt_count = r.attempt_count + 1,
           updated_at = now()
     where r.id = v_request.id
     returning r.* into v_request;

    return query
        select v_request.id, v_request.user_id, v_request.lease_token,
               v_request.lease_expires_at, v_request.attempt_count;
end;
$function$;

revoke all on function public.claim_account_deletion_request() from public, anon, authenticated;
grant execute on function public.claim_account_deletion_request() to service_role;

commit;
