-- Reject terminal writes from workers whose idempotency lease has expired.
-- A stale worker must not commit after its lease window, even before another
-- worker has reclaimed the reservation and rotated the fencing token.
-- Source-only migration: apply only through the approved migration process.
begin;

create or replace function public.complete_execution_idempotency(
    p_organization_id uuid,
    p_idempotency_key text,
    p_payload_fingerprint text,
    p_lease_token uuid,
    p_status text,
    p_response jsonb
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status not in ('succeeded', 'failed') or p_response is null then
        raise exception 'Invalid terminal execution state';
    end if;

    update public.execution_idempotency
       set status = p_status,
           response = p_response,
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

-- CREATE OR REPLACE preserves the existing service_role-only EXECUTE grant.
commit;
