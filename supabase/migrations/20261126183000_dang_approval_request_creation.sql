-- Durable creation of approval requests.
-- This migration is source-only until explicitly approved and applied.

begin;

create unique index approval_requests_pending_action_key
    on public.approval_requests (
        organization_id,
        request_id,
        tool_key,
        tool_version,
        payload_fingerprint
    )
    where status = 'pending';

create or replace function public.create_approval_request(
    p_organization_id uuid,
    p_request_id text,
    p_requester_id uuid,
    p_tool_key text,
    p_tool_version text,
    p_payload_fingerprint text,
    p_expires_at timestamptz
) returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_approval_id uuid;
begin
    if p_payload_fingerprint !~ '^[a-f0-9]{64}$' then
        raise exception 'Invalid payload fingerprint';
    end if;
    if p_expires_at <= now() or p_expires_at > now() + interval '1 hour' then
        raise exception 'Approval expiry must be within the next hour';
    end if;

    insert into public.approval_requests (
        organization_id,
        request_id,
        requester_id,
        tool_key,
        tool_version,
        payload_fingerprint,
        status,
        expires_at
    ) values (
        p_organization_id,
        p_request_id,
        p_requester_id,
        p_tool_key,
        p_tool_version,
        p_payload_fingerprint,
        'pending',
        p_expires_at
    )
    on conflict (
        organization_id,
        request_id,
        tool_key,
        tool_version,
        payload_fingerprint
    ) where status = 'pending'
    do update set updated_at = now()
    returning id into v_approval_id;

    return v_approval_id;
end;
$$;

revoke all on function public.create_approval_request(uuid, text, uuid, text, text, text, timestamptz)
    from public, anon, authenticated;
grant execute on function public.create_approval_request(uuid, text, uuid, text, text, text, timestamptz)
    to service_role;

commit;
