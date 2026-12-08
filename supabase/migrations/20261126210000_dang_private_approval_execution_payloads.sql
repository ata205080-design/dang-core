-- Store exact tool inputs for approval continuation in a service-only table.
-- This migration is source-only until explicitly reviewed and applied.

begin;

create table public.approval_execution_payloads (
    approval_id uuid primary key
        references public.approval_requests(id) on delete cascade,
    organization_id uuid not null
        references public.organizations(id) on delete cascade,
    execution_snapshot jsonb not null
        check (jsonb_typeof(execution_snapshot) = 'object'),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint approval_execution_payloads_org_approval_key
        unique (organization_id, approval_id)
);

alter table public.approval_execution_payloads enable row level security;
revoke all on public.approval_execution_payloads from public, anon, authenticated;
grant all on public.approval_execution_payloads to service_role;

drop function public.create_approval_request(
    uuid, text, uuid, text, text, text, timestamptz
);

create function public.create_approval_request(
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
    v_created boolean := false;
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
       or length(coalesce(p_execution_snapshot->>'idempotency_key', '')) not between 16 and 200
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
    do nothing
    returning id into v_approval_id;

    v_created := found;

    if not v_created then
        select id
          into v_approval_id
          from public.approval_requests
         where organization_id = p_organization_id
           and request_id = p_request_id
           and tool_key = p_tool_key
           and tool_version = p_tool_version
           and payload_fingerprint = p_payload_fingerprint
           and status = 'pending'
         for update;

        if v_approval_id is null then
            raise exception 'Approval request conflict could not be resolved';
        end if;
    end if;

    insert into public.approval_execution_payloads (
        approval_id,
        organization_id,
        execution_snapshot
    ) values (
        v_approval_id,
        p_organization_id,
        p_execution_snapshot
    )
    on conflict (approval_id)
    do update set
        execution_snapshot = excluded.execution_snapshot,
        updated_at = now()
    where exists (
        select 1
        from public.approval_requests a
        where a.id = v_approval_id
          and a.status = 'pending'
          and a.expires_at > now()
    );

    if v_created then
        insert into public.audit_events (
            organization_id, actor_user_id, event_type, target_type, target_id,
            outcome, details
        ) values (
            p_organization_id, p_requester_id, 'approval.requested',
            'approval', v_approval_id::text, 'success',
            jsonb_build_object(
                'approval_id', v_approval_id::text,
                'status', 'pending'
            )
        );
    end if;

    return v_approval_id;
end;
$$;

create or replace function public.get_approved_approval_execution_snapshot(
    p_organization_id uuid,
    p_approval_id uuid,
    p_requester_id uuid,
    p_tool_key text,
    p_tool_version text,
    p_payload_fingerprint text
) returns jsonb
language sql
security definer
set search_path = ''
as $$
    select payload.execution_snapshot
    from public.approval_execution_payloads payload
    join public.approval_requests approval
      on approval.id = payload.approval_id
     and approval.organization_id = payload.organization_id
    where payload.organization_id = p_organization_id
      and payload.approval_id = p_approval_id
      and approval.requester_id = p_requester_id
      and approval.tool_key = p_tool_key
      and approval.tool_version = p_tool_version
      and approval.payload_fingerprint = p_payload_fingerprint
      and approval.status = 'approved'
      and approval.expires_at > now()
      and approval.approver_id is not null
      and approval.approver_id <> approval.requester_id;
$$;

revoke all on function public.create_approval_request(
    uuid, text, uuid, text, text, text, timestamptz, jsonb
) from public, anon, authenticated;
grant execute on function public.create_approval_request(
    uuid, text, uuid, text, text, text, timestamptz, jsonb
) to service_role;

revoke all on function public.get_approved_approval_execution_snapshot(
    uuid, uuid, uuid, text, text, text
) from public, anon, authenticated;
grant execute on function public.get_approved_approval_execution_snapshot(
    uuid, uuid, uuid, text, text, text
) to service_role;

commit;
