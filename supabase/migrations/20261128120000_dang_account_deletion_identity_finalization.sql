begin;

alter table public.account_deletion_requests
    add column if not exists finalization_started_at timestamptz;

create or replace function public.begin_account_deletion_finalization(
    p_request_id uuid,
    p_lease_token uuid
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public, auth
as $function$
declare
    v_request_id uuid;
begin
    if auth.role() <> 'service_role' then
        raise exception 'Service role is required' using errcode = '42501';
    end if;
    if p_request_id is null or p_lease_token is null then
        raise exception 'Request ID and lease token are required' using errcode = '22004';
    end if;

    update public.account_deletion_requests
       set finalization_started_at = coalesce(finalization_started_at, now()),
           updated_at = now()
     where id = p_request_id
       and status = 'processing'
       and user_id is not null
       and lease_token = p_lease_token
       and lease_expires_at > now()
       and manual_review_required = false
     returning id into v_request_id;

    return v_request_id is not null;
end;
$function$;

create or replace function public.complete_account_deletion_finalization(
    p_request_id uuid,
    p_lease_token uuid
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public, auth
as $function$
declare
    v_request_id uuid;
begin
    if auth.role() <> 'service_role' then
        raise exception 'Service role is required' using errcode = '42501';
    end if;
    if p_request_id is null or p_lease_token is null then
        raise exception 'Request ID and lease token are required' using errcode = '22004';
    end if;

    update public.account_deletion_requests
       set status = 'completed',
           processed_at = coalesce(processed_at, now()),
           lease_token = null,
           lease_expires_at = null,
           manual_review_required = false,
           last_error_code = null,
           updated_at = now()
     where id = p_request_id
       and status = 'processing'
       and user_id is null
       and finalization_started_at is not null
       and lease_token = p_lease_token
       and lease_expires_at > now()
     returning id into v_request_id;

    return v_request_id is not null;
end;
$function$;

create or replace function public.recover_account_deletion_finalization()
returns integer
language plpgsql
security definer
set search_path = pg_catalog, public, auth
as $function$
declare
    v_recovered integer;
begin
    if auth.role() <> 'service_role' then
        raise exception 'Service role is required' using errcode = '42501';
    end if;

    with recovered as (
        update public.account_deletion_requests
           set status = 'completed',
               processed_at = coalesce(processed_at, now()),
               lease_token = null,
               lease_expires_at = null,
               manual_review_required = false,
               last_error_code = null,
               updated_at = now()
         where status = 'processing'
           and user_id is null
           and finalization_started_at is not null
         returning id
    )
    select count(*)::integer into v_recovered from recovered;

    return v_recovered;
end;
$function$;

-- A request whose identity has already been removed must stay in the
-- processing/recovery state; it must never be re-queued with a NULL user ID.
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
       and user_id is not null
       and lease_token = p_lease_token
       and lease_expires_at > now()
       and manual_review_required = false
     for update;

    if not found then
        return false;
    end if;

    if p_retryable and v_attempt_count < 5 then
        update public.account_deletion_requests
           set status = 'requested',
               next_attempt_at = now() + make_interval(secs => least(60 * (2 ^ greatest(v_attempt_count - 1, 0)), 3600)::integer),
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

revoke all on function public.begin_account_deletion_finalization(uuid, uuid) from public, anon, authenticated;
revoke all on function public.complete_account_deletion_finalization(uuid, uuid) from public, anon, authenticated;
revoke all on function public.recover_account_deletion_finalization() from public, anon, authenticated;
revoke all on function public.retry_account_deletion_request(uuid, uuid, text, boolean) from public, anon, authenticated;
grant execute on function public.begin_account_deletion_finalization(uuid, uuid) to service_role;
grant execute on function public.complete_account_deletion_finalization(uuid, uuid) to service_role;
grant execute on function public.recover_account_deletion_finalization() to service_role;
grant execute on function public.retry_account_deletion_request(uuid, uuid, text, boolean) to service_role;

commit;
