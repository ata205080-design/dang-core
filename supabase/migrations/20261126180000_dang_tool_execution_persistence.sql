-- DANG tool execution persistence
-- Review and apply only through an explicitly approved migration process.

begin;

alter table public.agent_runs
    add constraint agent_runs_organization_id_id_key unique (organization_id, id);

create table public.approval_requests (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations(id) on delete cascade,
    request_id text not null,
    requester_id uuid not null references auth.users(id) on delete restrict,
    approver_id uuid references auth.users(id) on delete restrict,
    tool_key text not null,
    tool_version text not null,
    payload_fingerprint text not null check (payload_fingerprint ~ '^[a-f0-9]{64}$'),
    status text not null default 'pending'
        check (status in ('pending', 'approved', 'rejected', 'expired', 'cancelled')),
    expires_at timestamptz not null,
    decided_at timestamptz,
    decision_reason text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint approval_requests_run_fk
        foreign key (organization_id, request_id)
        references public.agent_runs (organization_id, request_id) on delete cascade,
    constraint approval_requests_approver_distinct
        check (approver_id is null or approver_id <> requester_id),
    constraint approval_requests_decision_consistency
        check (
            (status = 'pending' and approver_id is null and decided_at is null)
            or (status in ('approved', 'rejected') and approver_id is not null and decided_at is not null)
            or status in ('expired', 'cancelled')
        )
);

create index approval_requests_org_status_expiry_idx
    on public.approval_requests (organization_id, status, expires_at);
create index approval_requests_org_request_idx
    on public.approval_requests (organization_id, request_id);

create table public.agent_run_steps (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations(id) on delete cascade,
    run_id uuid not null,
    step_index integer not null check (step_index >= 0),
    step_type text not null,
    tool_key text,
    status text not null
        check (status in ('pending', 'running', 'awaiting_approval', 'succeeded', 'failed', 'skipped')),
    input_fingerprint text check (input_fingerprint is null or input_fingerprint ~ '^[a-f0-9]{64}$'),
    output_summary jsonb not null default '{}'::jsonb,
    error_code text,
    attempt integer not null default 0 check (attempt >= 0),
    started_at timestamptz,
    completed_at timestamptz,
    created_at timestamptz not null default now(),
    constraint agent_run_steps_run_fk
        foreign key (organization_id, run_id)
        references public.agent_runs (organization_id, id) on delete cascade,
    constraint agent_run_steps_org_run_step_key
        unique (organization_id, run_id, step_index)
);

create index agent_run_steps_org_status_idx
    on public.agent_run_steps (organization_id, status, created_at desc);

create table public.execution_idempotency (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations(id) on delete cascade,
    idempotency_key text not null check (length(idempotency_key) between 16 and 200),
    request_id text not null,
    payload_fingerprint text not null check (payload_fingerprint ~ '^[a-f0-9]{64}$'),
    status text not null default 'reserved'
        check (status in ('reserved', 'succeeded', 'failed')),
    response jsonb,
    lease_expires_at timestamptz not null default (now() + interval '2 minutes'),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint execution_idempotency_org_key unique (organization_id, idempotency_key),
    constraint execution_idempotency_response_consistency
        check ((status = 'reserved' and response is null) or (status in ('succeeded', 'failed') and response is not null))
);

create index execution_idempotency_lease_idx
    on public.execution_idempotency (lease_expires_at)
    where status = 'reserved';

alter table public.approval_requests enable row level security;
alter table public.agent_run_steps enable row level security;
alter table public.execution_idempotency enable row level security;

revoke all on public.approval_requests from anon, authenticated;
revoke all on public.agent_run_steps from anon, authenticated;
revoke all on public.execution_idempotency from anon, authenticated;

grant select on public.approval_requests to authenticated;
grant select on public.agent_run_steps to authenticated;
grant all on public.approval_requests to service_role;
grant all on public.agent_run_steps to service_role;
grant all on public.execution_idempotency to service_role;

create policy approval_requests_select_own_or_manager
on public.approval_requests for select to authenticated
using (
    requester_id = (select auth.uid())
    or private.has_org_role(organization_id, array['owner', 'admin', 'manager']::text[])
);

create policy agent_run_steps_select_run_owner_or_manager
on public.agent_run_steps for select to authenticated
using (
    exists (
        select 1
        from public.agent_runs r
        where r.id = agent_run_steps.run_id
          and r.organization_id = agent_run_steps.organization_id
          and (
              r.user_id = (select auth.uid())
              or private.has_org_role(agent_run_steps.organization_id, array['owner', 'admin', 'manager']::text[])
          )
    )
);

create or replace function public.reserve_execution_idempotency(
    p_organization_id uuid,
    p_idempotency_key text,
    p_request_id text,
    p_payload_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_row public.execution_idempotency%rowtype;
begin
    insert into public.execution_idempotency (
        organization_id, idempotency_key, request_id, payload_fingerprint
    ) values (
        p_organization_id, p_idempotency_key, p_request_id, p_payload_fingerprint
    )
    on conflict (organization_id, idempotency_key) do nothing
    returning * into v_row;

    if found then
        return jsonb_build_object('outcome', 'acquired', 'record_id', v_row.id);
    end if;

    select * into v_row
    from public.execution_idempotency
    where organization_id = p_organization_id
      and idempotency_key = p_idempotency_key
    for update;

    if v_row.payload_fingerprint <> p_payload_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    if v_row.status in ('succeeded', 'failed') then
        return jsonb_build_object('outcome', 'replayed', 'response', v_row.response);
    end if;

    if v_row.lease_expires_at <= now() then
        update public.execution_idempotency
        set lease_expires_at = now() + interval '2 minutes',
            request_id = p_request_id,
            updated_at = now()
        where id = v_row.id;
        return jsonb_build_object('outcome', 'acquired', 'record_id', v_row.id);
    end if;

    return jsonb_build_object('outcome', 'in_progress');
end;
$$;

create or replace function public.complete_execution_idempotency(
    p_organization_id uuid,
    p_idempotency_key text,
    p_payload_fingerprint text,
    p_status text,
    p_response jsonb
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_status not in ('succeeded', 'failed') or p_response is null then
        raise exception 'Invalid terminal idempotency state';
    end if;

    update public.execution_idempotency
    set status = p_status,
        response = p_response,
        updated_at = now()
    where organization_id = p_organization_id
      and idempotency_key = p_idempotency_key
      and payload_fingerprint = p_payload_fingerprint
      and status = 'reserved';

    return found;
end;
$$;

revoke all on function public.reserve_execution_idempotency(uuid, text, text, text) from public, anon, authenticated;
revoke all on function public.complete_execution_idempotency(uuid, text, text, text, jsonb) from public, anon, authenticated;
grant execute on function public.reserve_execution_idempotency(uuid, text, text, text) to service_role;
grant execute on function public.complete_execution_idempotency(uuid, text, text, text, jsonb) to service_role;

commit;
