-- Atomically persist a suspended Harness checkpoint, transition the run out of
-- the claimable state set, and relinquish the exact active lease.
-- Source-only migration. Requires the canonical agent_runs table and the prior
-- run-lease migrations; validate on a disposable database before any deployment.

begin;

alter table public.agent_runs
    drop constraint if exists agent_runs_status_check;

alter table public.agent_runs
    add constraint agent_runs_status_check
    check (
        status = any (
            array[
                'queued'::text,
                'running'::text,
                'waiting_for_approval'::text,
                'waiting_for_user'::text,
                'paused'::text,
                'succeeded'::text,
                'blocked'::text,
                'failed'::text,
                'cancelled'::text
            ]
        )
    );

create table public.agent_run_checkpoints (
    organization_id uuid not null,
    run_id uuid not null,
    actor_id uuid not null references auth.users(id) on delete cascade,
    request_id text not null,
    state text not null check (
        state in ('waiting_for_approval', 'waiting_for_user', 'paused')
    ),
    checkpoint_version integer not null check (checkpoint_version >= 1),
    snapshot jsonb not null check (
        jsonb_typeof(snapshot) = 'object'
        and pg_column_size(snapshot) <= 131072
    ),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint agent_run_checkpoints_pkey primary key (organization_id, run_id),
    constraint agent_run_checkpoints_run_fk
        foreign key (organization_id, run_id)
        references public.agent_runs (organization_id, id) on delete cascade
);

create index agent_run_checkpoints_actor_idx
    on public.agent_run_checkpoints (organization_id, actor_id, updated_at desc);

alter table public.agent_run_checkpoints enable row level security;
revoke all on public.agent_run_checkpoints from public, anon, authenticated;
grant all on public.agent_run_checkpoints to service_role;

create or replace function public.suspend_agent_run(
    p_organization_id uuid,
    p_run_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_state text,
    p_checkpoint_version integer,
    p_snapshot jsonb
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
    v_lease public.agent_run_leases%rowtype;
    v_existing_checkpoint_version integer;
    v_existing_snapshot_version integer;
    v_snapshot_version integer;
    v_has_checkpoint boolean := false;
begin
    if p_organization_id is null
       or p_run_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_lease_token is null
       or length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or p_state is null
       or p_state not in ('waiting_for_approval', 'waiting_for_user', 'paused')
       or p_checkpoint_version is null
       or p_checkpoint_version < 1
       or p_snapshot is null
       or jsonb_typeof(p_snapshot) <> 'object'
       or pg_column_size(p_snapshot) > 131072
       or p_snapshot->>'run_id' is distinct from p_run_id::text
       or p_snapshot->>'organization_id' is distinct from p_organization_id::text
       or p_snapshot->>'actor_id' is distinct from p_actor_id::text
       or p_snapshot->>'request_id' is distinct from p_request_id::text
       or p_snapshot->>'state' is distinct from p_state
       or p_snapshot->>'checkpoint_version' is distinct from p_checkpoint_version::text
       or coalesce(p_snapshot->>'version', '') !~ '^[0-9]+ 'Invalid durable run suspension request'
            using errcode = '22023';
    end if;

    -- Lock ordering matches claim and terminal completion: run first, lease second.
    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.id = p_run_id
     for update;

    if not found
       or v_run.status <> 'running'
       or v_run.user_id is distinct from p_actor_id
       or v_run.request_id is distinct from p_request_id::text
       or not exists (
            select 1
              from public.organization_members m
             where m.organization_id = p_organization_id
               and m.user_id = p_actor_id
               and m.status = 'active'
       ) then
        return false;
    end if;

    select l.*
      into v_lease
      from public.agent_run_leases l
     where l.organization_id = p_organization_id
       and l.run_id = p_run_id
     for update;

    if not found
       or v_lease.worker_id <> btrim(p_worker_id)
       or v_lease.lease_token <> p_lease_token
       or v_lease.expires_at <= now() then
        return false;
    end if;

    v_snapshot_version := (p_snapshot->>'version')::integer;

    select c.checkpoint_version, (c.snapshot->>'version')::integer
      into v_existing_checkpoint_version, v_existing_snapshot_version
      from public.agent_run_checkpoints c
     where c.organization_id = p_organization_id
       and c.run_id = p_run_id
     for update;
    v_has_checkpoint := found;

    if (not v_has_checkpoint and (
            p_checkpoint_version <> 1 or v_snapshot_version < 1
       ))
       or (v_has_checkpoint and (
            v_existing_checkpoint_version <> p_checkpoint_version - 1
            or v_existing_snapshot_version is null
            or v_snapshot_version <= v_existing_snapshot_version
       )) then
        return false;
    end if;

    insert into public.agent_run_checkpoints (
        organization_id, run_id, actor_id, request_id, state,
        checkpoint_version, snapshot, updated_at
    ) values (
        p_organization_id, p_run_id, p_actor_id, p_request_id::text, p_state,
        p_checkpoint_version, p_snapshot, now()
    )
    on conflict (organization_id, run_id) do update
       set actor_id = excluded.actor_id,
           request_id = excluded.request_id,
           state = excluded.state,
           checkpoint_version = excluded.checkpoint_version,
           snapshot = excluded.snapshot,
           updated_at = now()
     where public.agent_run_checkpoints.checkpoint_version = p_checkpoint_version - 1;

    if not found then
        return false;
    end if;

    update public.agent_run_leases
       set expires_at = now(), heartbeat_at = now(), updated_at = now()
     where organization_id = p_organization_id
       and run_id = p_run_id
       and worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and expires_at > now();

    if not found then
        raise exception 'Durable run lease changed during suspension'
            using errcode = '40001';
    end if;

    update public.agent_runs
       set status = p_state
     where organization_id = p_organization_id
       and id = p_run_id
       and status = 'running';

    if not found then
        raise exception 'Durable run state changed during suspension'
            using errcode = '40001';
    end if;

    return true;
end;
$$;

revoke all on function public.suspend_agent_run(
    uuid, uuid, uuid, uuid, text, uuid, text, integer, jsonb
) from public, anon, authenticated;
grant execute on function public.suspend_agent_run(
    uuid, uuid, uuid, uuid, text, uuid, text, integer, jsonb
) to service_role;

comment on table public.agent_run_checkpoints is
    'Tenant- and actor-bound immutable-version checkpoint snapshots for suspended durable runs.';
comment on function public.suspend_agent_run(
    uuid, uuid, uuid, uuid, text, uuid, text, integer, jsonb
) is
    'Atomically persists a versioned waiting checkpoint, moves the run out of claimable status, and expires the exact active lease.';

commit;
 then
        raise exception 'Invalid durable run suspension request'
            using errcode = '22023';
    end if;

    -- Lock ordering matches claim and terminal completion: run first, lease second.
    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.id = p_run_id
     for update;

    if not found
       or v_run.status <> 'running'
       or v_run.user_id is distinct from p_actor_id
       or v_run.request_id is distinct from p_request_id::text
       or not exists (
            select 1
              from public.organization_members m
             where m.organization_id = p_organization_id
               and m.user_id = p_actor_id
               and m.status = 'active'
       ) then
        return false;
    end if;

    select l.*
      into v_lease
      from public.agent_run_leases l
     where l.organization_id = p_organization_id
       and l.run_id = p_run_id
     for update;

    if not found
       or v_lease.worker_id <> btrim(p_worker_id)
       or v_lease.lease_token <> p_lease_token
       or v_lease.expires_at <= now() then
        return false;
    end if;

    v_snapshot_version := (p_snapshot->>'version')::integer;

    select c.checkpoint_version, (c.snapshot->>'version')::integer
      into v_existing_checkpoint_version, v_existing_snapshot_version
      from public.agent_run_checkpoints c
     where c.organization_id = p_organization_id
       and c.run_id = p_run_id
     for update;
    v_has_checkpoint := found;

    if (not v_has_checkpoint and (
            p_checkpoint_version <> 1 or v_snapshot_version < 1
       ))
       or (v_has_checkpoint and (
            v_existing_checkpoint_version <> p_checkpoint_version - 1
            or v_existing_snapshot_version is null
            or v_snapshot_version <= v_existing_snapshot_version
       )) then
        return false;
    end if;

    insert into public.agent_run_checkpoints (
        organization_id, run_id, actor_id, request_id, state,
        checkpoint_version, snapshot, updated_at
    ) values (
        p_organization_id, p_run_id, p_actor_id, p_request_id::text, p_state,
        p_checkpoint_version, p_snapshot, now()
    )
    on conflict (organization_id, run_id) do update
       set actor_id = excluded.actor_id,
           request_id = excluded.request_id,
           state = excluded.state,
           checkpoint_version = excluded.checkpoint_version,
           snapshot = excluded.snapshot,
           updated_at = now()
     where public.agent_run_checkpoints.checkpoint_version = p_checkpoint_version - 1;

    if not found then
        return false;
    end if;

    update public.agent_run_leases
       set expires_at = now(), heartbeat_at = now(), updated_at = now()
     where organization_id = p_organization_id
       and run_id = p_run_id
       and worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and expires_at > now();

    if not found then
        raise exception 'Durable run lease changed during suspension'
            using errcode = '40001';
    end if;

    update public.agent_runs
       set status = p_state
     where organization_id = p_organization_id
       and id = p_run_id
       and status = 'running';

    if not found then
        raise exception 'Durable run state changed during suspension'
            using errcode = '40001';
    end if;

    return true;
end;
$$;

revoke all on function public.suspend_agent_run(
    uuid, uuid, uuid, uuid, text, uuid, text, integer, jsonb
) from public, anon, authenticated;
grant execute on function public.suspend_agent_run(
    uuid, uuid, uuid, uuid, text, uuid, text, integer, jsonb
) to service_role;

comment on table public.agent_run_checkpoints is
    'Tenant- and actor-bound immutable-version checkpoint snapshots for suspended durable runs.';
comment on function public.suspend_agent_run(
    uuid, uuid, uuid, uuid, text, uuid, text, integer, jsonb
) is
    'Atomically persists a versioned waiting checkpoint, moves the run out of claimable status, and expires the exact active lease.';

commit;
