-- Tenant-scoped audit scope is captured before deletion and survives auth identity removal.
-- Request, completion, recovery, and retry transitions remain transactionally coupled to audit.
begin;
create table if not exists public.account_deletion_audit_scopes (
    request_id uuid not null references public.account_deletion_requests(id) on delete cascade,
    organization_id uuid not null references public.organizations(id) on delete cascade,
    created_at timestamptz not null default now(),
    primary key (request_id, organization_id)
);
revoke all on public.account_deletion_audit_scopes from public, anon, authenticated;
grant all on public.account_deletion_audit_scopes to service_role;
create or replace function public.request_account_deletion()
returns table (
    request_id uuid,
    status text,
    requested_at timestamptz,
    was_existing boolean
)
language plpgsql
security definer
set search_path = pg_catalog, public, auth
as $function$
declare
    v_user_id uuid := auth.uid();
    v_request public.account_deletion_requests%rowtype;
begin
    if v_user_id is null then
        raise exception 'Authenticated user is required'
            using errcode = '42501';
    end if;

    select r.* into v_request
      from public.account_deletion_requests as r
     where r.user_id = v_user_id
       and r.status in ('requested', 'processing')
     order by r.requested_at desc
     limit 1
     for update;

    if found then
        return query select v_request.id, v_request.status, v_request.requested_at, true;
        return;
    end if;

    begin
        insert into public.account_deletion_requests (user_id)
        values (v_user_id)
        returning * into v_request;
    exception when unique_violation then
        select r.* into v_request
          from public.account_deletion_requests as r
         where r.user_id = v_user_id
           and r.status in ('requested', 'processing')
         order by r.requested_at desc
         limit 1
         for update;
        if not found then
            raise;
        end if;
        return query select v_request.id, v_request.status, v_request.requested_at, true;
        return;
    end;

    insert into public.account_deletion_audit_scopes (request_id, organization_id)
    select v_request.id, m.organization_id
      from public.organization_members m
     where m.user_id = v_user_id and m.status = 'active'
    on conflict do nothing;

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id,
        outcome, details
    )
    select s.organization_id, v_user_id, 'privacy.deletion.requested',
           'account', v_request.id::text, 'success',
           jsonb_build_object('request_id', v_request.id::text, 'status', 'requested', 'source', 'self_service')
      from public.account_deletion_audit_scopes s
     where s.request_id = v_request.id;

    return query select v_request.id, v_request.status, v_request.requested_at, false;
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

    if v_request_id is null then
        return false;
    end if;
    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id,
        outcome, details
    )
    select s.organization_id, null, 'privacy.deletion.completed',
           'account', v_request_id::text, 'success',
           jsonb_build_object('request_id', v_request_id::text, 'status', 'completed', 'source', 'account_deletion_worker')
      from public.account_deletion_audit_scopes s
     where s.request_id = v_request_id;
    return true;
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

    with recovered as materialized (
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
    ),
    audit_rows as (
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id,
            outcome, details
        )
        select s.organization_id, null, 'privacy.deletion.completed',
               'account', r.id::text, 'success',
               jsonb_build_object('request_id', r.id::text, 'status', 'completed', 'source', 'account_deletion_recovery')
          from recovered r
          join public.account_deletion_audit_scopes s on s.request_id = r.id
        returning id
    )
    select count(*)::integer into v_recovered from recovered;

    return v_recovered;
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
    v_resulting_status text;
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
        v_resulting_status := 'requested';
        update public.account_deletion_requests
           set status = 'requested',
               next_attempt_at = now() + make_interval(secs => least(60 * (2 ^ greatest(v_attempt_count - 1, 0)), 3600)::integer),
               lease_token = null,
               lease_expires_at = null,
               last_error_code = p_error_code,
               updated_at = now()
         where id = p_request_id;
    else
        v_resulting_status := 'manual_review_required';
        update public.account_deletion_requests
           set lease_token = null,
               lease_expires_at = null,
               manual_review_required = true,
               last_error_code = p_error_code,
               updated_at = now()
         where id = p_request_id;
    end if;
    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id,
        outcome, details
    )
    select s.organization_id, null, 'privacy.deletion.failed',
           'account', p_request_id::text, 'failure',
           jsonb_build_object(
               'request_id', p_request_id::text,
               'status', v_resulting_status,
               'error_code', p_error_code,
               'source', 'account_deletion_worker'
           )
      from public.account_deletion_audit_scopes s
     where s.request_id = p_request_id;
    return true;
end;
$function$;
commit;
