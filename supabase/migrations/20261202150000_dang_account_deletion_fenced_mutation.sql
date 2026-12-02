begin;

-- Fence every destructive resource mutation against the currently-held worker lease.
-- The row lock is held for the complete nested mutation transaction, so a reclaim,
-- heartbeat renewal, or retry cannot replace the token midway through this mutation.
create or replace function public.mutate_account_deletion_resource_fenced(
    p_request_id uuid,
    p_lease_token uuid,
    p_user_id uuid,
    p_resource_key text,
    p_expected_count integer,
    p_disposition text
)
returns integer
language plpgsql
security definer
set search_path = pg_catalog, public, auth
as $function$
declare
    v_request public.account_deletion_requests%rowtype;
    v_affected integer;
begin
    if auth.role() <> 'service_role' then
        raise exception 'Service role is required' using errcode = '42501';
    end if;
    if p_request_id is null or p_lease_token is null or p_user_id is null then
        raise exception 'Request ID, lease token, and user ID are required' using errcode = '22004';
    end if;

    select r.* into v_request
      from public.account_deletion_requests r
     where r.id = p_request_id
     for update;

    if not found
       or v_request.user_id is distinct from p_user_id
       or v_request.status <> 'processing'
       or v_request.lease_token is distinct from p_lease_token
       or v_request.lease_expires_at is null
       or v_request.lease_expires_at <= clock_timestamp()
       or v_request.manual_review_required then
        raise exception 'Account deletion lease is not current; stale worker mutation rejected'
            using errcode = '42501';
    end if;

    -- The legacy RPC performs the reviewed inventory, preflight, disposition,
    -- and row-count checks. It executes in this same transaction while the
    -- request row lock prevents another worker from replacing the lease.
    v_affected := public.mutate_account_deletion_resource(
        p_user_id, p_resource_key, p_expected_count, p_disposition
    );
    return v_affected;
end;
$function$;

revoke all on function public.mutate_account_deletion_resource_fenced(uuid, uuid, uuid, text, integer, text)
    from public, anon, authenticated;
-- Prevent the worker role from bypassing the lease-enforcing wrapper.
revoke all on function public.mutate_account_deletion_resource(uuid, text, integer, text)
    from public, anon, authenticated, service_role;
grant execute on function public.mutate_account_deletion_resource_fenced(uuid, uuid, uuid, text, integer, text)
    to service_role;

commit;
