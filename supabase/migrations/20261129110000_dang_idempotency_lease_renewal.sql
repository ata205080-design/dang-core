-- Allow long-running tool executions to renew their own live idempotency lease.
-- Renewal is fenced by tenant, key, fingerprint, token, status, and current expiry.
-- Source-only migration; do not apply without explicit approval.
begin;

create or replace function public.renew_execution_idempotency_lease(
    p_organization_id uuid,
    p_idempotency_key text,
    p_payload_fingerprint text,
    p_lease_token uuid,
    p_lease_seconds integer default 120
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_lease_seconds < 15 or p_lease_seconds > 300 then
        raise exception 'Invalid idempotency lease duration';
    end if;

    update public.execution_idempotency
       set lease_expires_at = now() + make_interval(secs => p_lease_seconds),
           updated_at = now()
     where organization_id = p_organization_id
       and idempotency_key = p_idempotency_key
       and payload_fingerprint = p_payload_fingerprint
       and lease_token = p_lease_token
       and status = 'reserved'
       and lease_expires_at > now();

    return found;
end;
$$;

revoke all on function public.renew_execution_idempotency_lease(uuid, text, text, uuid, integer)
    from public, anon, authenticated;
grant execute on function public.renew_execution_idempotency_lease(uuid, text, text, uuid, integer)
    to service_role;

commit;
