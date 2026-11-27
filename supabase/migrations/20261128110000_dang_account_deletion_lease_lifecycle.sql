begin;

alter table public.account_deletion_requests
    add column if not exists manual_review_required boolean not null default false;

create index if not exists account_deletion_requests_manual_review_idx
    on public.account_deletion_requests (requested_at)
    where manual_review_required = true;

create or replace function public.renew_account_deletion_lease(
    p_request_id uuid,
    p_lease_token uuid
)
returns timestamptz
language plpgsql
security definer
set search_path = pg_catalog, public, auth
as $function$
declare
    v_expires_at timestamptz;
begin
    if auth.role() <> 'service_role' then
        raise exception 'Service role is required' using errcode = '42501';
    end if;
    if p_request_id is null or p_lease_token is null then
        raise exception 'Request ID and lease token are required' using errcode = '22004';
    end if;

    update public.account_deletion_requests
       set lease_expires_at = now() + interval '5 minutes',
           updated_at = now()
     where id = p_request_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > now()
       and manual_review_required = false
     returning lease_expires_at into v_expires_at;

    return v_expires_at;
end;
$function$;

create or replace function public.retry_account_deletion_request(
    p_request_id uuid,
    p_lease_token uuid,
    p_error_code text,
    p_retryable boolean default true
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public, auth
as $function$
declare
    v_attempt_count integer;
    v_delay_seconds integer;
begin
    if auth.role() <> 'service_role' then
        raise exception 'Service role is required' using errcode = '42501';
    end if;
    if p_request_id is null or p_lease_token is null then
        raise exception 'Request ID and lease token are required' using errcode = '22004';
    end if;
    if p_error_code is null or length(p_error_code) = 0 or length(p_error_code) > 64
       or p_error_code !~ '^[A-Z0-9_]+$' then
        raise exception 'Invalid error code' using errcode = '22023';
    end if;

    select attempt_count into v_attempt_count
      from public.account_deletion_requests
     where id = p_request_id
       and status = 'processing'
       and lease_token = p_lease_token
       and lease_expires_at > now()
       and manual_review_required = false
     for update;

    if not found then
        return false;
    end if;

    if p_retryable and v_attempt_count < 5 then
        v_delay_seconds := least(60 * (2 ^ greatest(v_attempt_count - 1, 0)), 3600)::integer;
        update public.account_deletion_requests
           set status = 'requested',
               next_attempt_at = now() + make_interval(secs => v_delay_seconds),
               lease_token = null,
               lease_expires_at = null,
               last_error_code = p_error_code,
               updated_at = now()
         where id = p_request_id;
    else
        update public.account_deletion_requests
           set lease_token = null,
               lease_expires_at = null,
               manual_review_required = true,
               last_error_code = p_error_code,
               updated_at = now()
         where id = p_request_id;
    end if;
    return true;
end;
$function$;

create or replace function public.list_account_deletion_manual_review()
returns table (request_id uuid, requested_at timestamptz, attempt_count integer, last_error_code text)
language plpgsql
security definer
set search_path = pg_catalog, public, auth
as $function$
begin
    if auth.role() <> 'service_role' then
        raise exception 'Service role is required' using errcode = '42501';
    end if;
    return query
        select r.id, r.requested_at, r.attempt_count, r.last_error_code
          from public.account_deletion_requests r
         where r.manual_review_required = true
         order by r.requested_at asc;
end;
$function$;

revoke all on function public.renew_account_deletion_lease(uuid, uuid) from public, anon, authenticated;
revoke all on function public.retry_account_deletion_request(uuid, uuid, text, boolean) from public, anon, authenticated;
revoke all on function public.list_account_deletion_manual_review() from public, anon, authenticated;
grant execute on function public.renew_account_deletion_lease(uuid, uuid) to service_role;
grant execute on function public.retry_account_deletion_request(uuid, uuid, text, boolean) to service_role;
grant execute on function public.list_account_deletion_manual_review() to service_role;

commit;
