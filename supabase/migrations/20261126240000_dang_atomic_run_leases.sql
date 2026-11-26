-- Atomic, tenant-scoped run leases with fencing tokens.
-- Source-only migration. Do not apply without explicit deployment approval.
begin;

create table public.agent_run_leases (
    organization_id uuid not null,
    run_id uuid not null,
    worker_id text not null check (length(btrim(worker_id)) between 1 and 128),
    lease_token uuid not null default gen_random_uuid(),
    expires_at timestamptz not null,
    heartbeat_at timestamptz not null default now(),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint agent_run_leases_pkey primary key (organization_id, run_id),
    constraint agent_run_leases_run_fk
        foreign key (organization_id, run_id)
        references public.agent_runs (organization_id, id) on delete cascade
);

create index agent_run_leases_expiry_idx on public.agent_run_leases (expires_at);
alter table public.agent_run_leases enable row level security;
revoke all on public.agent_run_leases from anon, authenticated;
grant all on public.agent_run_leases to service_role;

create or replace function public.claim_agent_run(
    p_organization_id uuid, p_run_id uuid, p_worker_id text,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_status text;
    v_lease public.agent_run_leases%rowtype;
begin
    if p_lease_seconds < 15 or p_lease_seconds > 300
       or length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128 then
        raise exception 'Invalid run lease request';
    end if;

    select r.status into v_status
      from public.agent_runs r
     where r.id = p_run_id and r.organization_id = p_organization_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;
    if v_status not in ('queued', 'running') then
        return jsonb_build_object('outcome', 'not_claimable', 'status', v_status);
    end if;

    insert into public.agent_run_leases (
        organization_id, run_id, worker_id, lease_token, expires_at, heartbeat_at, updated_at
    ) values (
        p_organization_id, p_run_id, btrim(p_worker_id), gen_random_uuid(),
        now() + make_interval(secs => p_lease_seconds), now(), now()
    )
    on conflict (organization_id, run_id) do update
       set worker_id = excluded.worker_id,
           lease_token = gen_random_uuid(),
           expires_at = excluded.expires_at,
           heartbeat_at = now(),
           updated_at = now()
     where public.agent_run_leases.expires_at <= now()
    returning * into v_lease;

    if not found then
        return jsonb_build_object('outcome', 'busy');
    end if;

    update public.agent_runs
       set status = 'running'
     where id = p_run_id and organization_id = p_organization_id
       and status in ('queued', 'running');

    return jsonb_build_object(
        'outcome', 'acquired', 'worker_id', v_lease.worker_id,
        'lease_token', v_lease.lease_token, 'expires_at', v_lease.expires_at
    );
end;
$$;

create or replace function public.renew_agent_run_lease(
    p_organization_id uuid, p_run_id uuid, p_worker_id text,
    p_lease_token uuid, p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_lease public.agent_run_leases%rowtype;
begin
    if p_lease_seconds < 15 or p_lease_seconds > 300 then
        raise exception 'Invalid run lease duration';
    end if;

    update public.agent_run_leases
       set expires_at = now() + make_interval(secs => p_lease_seconds),
           heartbeat_at = now(), updated_at = now()
     where organization_id = p_organization_id and run_id = p_run_id
       and worker_id = p_worker_id and lease_token = p_lease_token
       and expires_at > now()
    returning * into v_lease;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired', 'worker_id', v_lease.worker_id,
        'lease_token', v_lease.lease_token, 'expires_at', v_lease.expires_at
    );
end;
$$;

create or replace function public.release_agent_run_lease(
    p_organization_id uuid, p_run_id uuid, p_worker_id text, p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_run_leases
       set expires_at = now(), heartbeat_at = now(), updated_at = now()
     where organization_id = p_organization_id and run_id = p_run_id
       and worker_id = p_worker_id and lease_token = p_lease_token
       and expires_at > now();
    return found;
end;
$$;

revoke all on function public.claim_agent_run(uuid, uuid, text, integer) from public, anon, authenticated;
revoke all on function public.renew_agent_run_lease(uuid, uuid, text, uuid, integer) from public, anon, authenticated;
revoke all on function public.release_agent_run_lease(uuid, uuid, text, uuid) from public, anon, authenticated;
grant execute on function public.claim_agent_run(uuid, uuid, text, integer) to service_role;
grant execute on function public.renew_agent_run_lease(uuid, uuid, text, uuid, integer) to service_role;
grant execute on function public.release_agent_run_lease(uuid, uuid, text, uuid) to service_role;

commit;
