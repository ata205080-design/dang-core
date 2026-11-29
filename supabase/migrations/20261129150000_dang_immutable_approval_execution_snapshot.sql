-- Preserve the exact approved execution snapshot across duplicate pending requests.
-- Source-only until the missing canonical baseline sources are recovered and reviewed.

begin;

create or replace function public.create_approval_request(
    p_organization_id uuid,
    p_request_id text,
    p_requester_id uuid,
    p_tool_key text,
    p_tool_version text,
    p_payload_fingerprint text,
    p_expires_at timestamptz,
    p_execution_snapshot jsonb
) returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_approval_id uuid;
    v_existing_snapshot jsonb;
begin
    if p_payload_fingerprint !~ '^[a-f0-9]{64}$' then
        raise exception 'Invalid payload fingerprint';
    end if;
    if p_expires_at <= now() or p_expires_at > now() + interval '1 hour' then
        raise exception 'Approval expiry must be within the next hour';
    end if;
    if jsonb_typeof(p_execution_snapshot) <> 'object'
       or p_execution_snapshot->>'tool_id' is distinct from p_tool_key
       or p_execution_snapshot->>'tool_version' is distinct from p_tool_version
       or coalesce(jsonb_typeof(p_execution_snapshot->'arguments'), 'null') <> 'object'
       or coalesce(p_execution_snapshot->>'idempotency_key', '')
            !~ '^[A-Za-z0-9:_-]{16,128}$'
    then
        raise exception 'Invalid execution snapshot';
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

    insert into public.approval_execution_payloads (
        approval_id,
        organization_id,
        execution_snapshot
    ) values (
        v_approval_id,
        p_organization_id,
        p_execution_snapshot
    )
    on conflict (approval_id) do nothing;

    select payload.execution_snapshot
      into v_existing_snapshot
      from public.approval_execution_payloads payload
     where payload.organization_id = p_organization_id
       and payload.approval_id = v_approval_id
     for update;

    if not found or v_existing_snapshot is distinct from p_execution_snapshot then
        raise exception 'Approval execution snapshot is immutable';
    end if;

    return v_approval_id;
end;
$$;

revoke all on function public.create_approval_request(
    uuid, text, uuid, text, text, text, timestamptz, jsonb
) from public, anon, authenticated;
grant execute on function public.create_approval_request(
    uuid, text, uuid, text, text, text, timestamptz, jsonb
) to service_role;

commit;
