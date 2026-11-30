-- Authenticated, checkpoint-version-fenced, idempotent resume for suspended runs.
-- Approval waits are intentionally excluded; they must pass through the approval gate.
-- Source-only migration. Validate against the full baseline and preceding feature
-- migrations on a disposable PostgreSQL database before any production rollout.

begin;

-- A resumed snapshot is persisted as running; keep its relational state in sync.
alter table public.agent_run_checkpoints
    drop constraint if exists agent_run_checkpoints_state_check;
alter table public.agent_run_checkpoints
    add constraint agent_run_checkpoints_state_check
    check (state in ('waiting_for_approval', 'waiting_for_user', 'paused', 'running'));

create table public.agent_run_resume_requests (
    organization_id uuid not null,
    idempotency_key text not null check (length(btrim(idempotency_key)) between 1 and 200),
    run_id uuid not null,
    actor_id uuid not null references auth.users(id) on delete cascade,
    request_id text not null,
    worker_id text not null check (length(btrim(worker_id)) between 1 and 128),
    lease_seconds integer not null check (lease_seconds between 15 and 300),
    expected_checkpoint_version integer not null check (expected_checkpoint_version >= 1),
    expected_snapshot_version integer not null check (expected_snapshot_version >= 0),
    request_fingerprint text not null check (request_fingerprint ~ '^[0-9a-f]{64}$'),
    lease_token uuid not null,
    lease_expires_at timestamptz not null,
    resumed_at timestamptz not null default now(),
    constraint agent_run_resume_requests_pkey
        primary key (organization_id, idempotency_key),
    constraint agent_run_resume_requests_run_fk
        foreign key (organization_id, run_id)
        references public.agent_runs (organization_id, id) on delete cascade
);

create index agent_run_resume_requests_run_idx
    on public.agent_run_resume_requests (organization_id, run_id, resumed_at desc);

alter table public.agent_run_resume_requests enable row level security;
revoke all on public.agent_run_resume_requests from public, anon, authenticated;
grant all on public.agent_run_resume_requests to service_role;

create or replace function public.resume_agent_run(
    p_organization_id uuid,
    p_run_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_worker_id text,
    p_lease_seconds integer,
    p_expected_checkpoint_version integer,
    p_expected_snapshot_version integer,
    p_idempotency_key text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
    v_checkpoint public.agent_run_checkpoints%rowtype;
    v_lease public.agent_run_leases%rowtype;
    v_prior public.agent_run_resume_requests%rowtype;
    v_token uuid;
    v_expires_at timestamptz;
    v_fingerprint text;
    v_snapshot jsonb;
begin
    if p_organization_id is null
       or p_run_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_lease_seconds is null
       or p_lease_seconds < 15 or p_lease_seconds > 300
       or length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128
       or length(btrim(coalesce(p_idempotency_key, ''))) not between 1 and 200
       or p_expected_checkpoint_version is null
       or p_expected_checkpoint_version < 1
       or p_expected_snapshot_version is null
       or p_expected_snapshot_version < 0
       or p_expected_snapshot_version >= 2147483647 then
        raise exception 'Invalid durable run resume request'
            using errcode = '22023';
    end if;

    -- Serialize reuse of the same idempotency key across runs in one tenant.
    perform pg_catalog.pg_advisory_xact_lock(
        pg_catalog.hashtextextended(
            p_organization_id::text || ':' || btrim(p_idempotency_key), 0
        )
    );

    -- Lock ordering matches claim, suspend, and terminal completion.
    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.id = p_run_id
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    v_fingerprint := encode(
        extensions.digest(
            convert_to(
                jsonb_build_object(
                    'organization_id', p_organization_id,
                    'run_id', p_run_id,
                    'actor_id', p_actor_id,
                    'request_id', p_request_id,
                    'worker_id', btrim(p_worker_id),
                    'lease_seconds', p_lease_seconds,
                    'checkpoint_version', p_expected_checkpoint_version,
                    'snapshot_version', p_expected_snapshot_version
                )::text,
                'UTF8'
            ),
            'sha256'
        ),
        'hex'
    );

    select q.*
      into v_prior
      from public.agent_run_resume_requests q
     where q.organization_id = p_organization_id
       and q.idempotency_key = btrim(p_idempotency_key)
     for update;

    if found then
        if v_prior.run_id <> p_run_id
           or v_prior.actor_id <> p_actor_id
           or v_prior.request_id <> p_request_id::text
           or v_prior.worker_id <> btrim(p_worker_id)
           or v_prior.lease_seconds <> p_lease_seconds
           or v_prior.expected_checkpoint_version <> p_expected_checkpoint_version
           or v_prior.expected_snapshot_version <> p_expected_snapshot_version
           or v_prior.request_fingerprint <> v_fingerprint
           or v_run.user_id is distinct from p_actor_id
           or v_run.request_id <> p_request_id::text
           or not exists (
                select 1
                  from public.organization_members m
                 where m.organization_id = p_organization_id
                   and m.user_id = p_actor_id
                   and m.status = 'active'
           ) then
            return jsonb_build_object('outcome', 'lost');
        end if;

        select l.*
          into v_lease
          from public.agent_run_leases l
         where l.organization_id = p_organization_id
           and l.run_id = p_run_id
         for update;

        if not found
           or v_lease.worker_id <> btrim(p_worker_id)
           or v_lease.lease_token <> v_prior.lease_token
           or v_lease.expires_at <= now()
           or v_run.status <> 'running' then
            return jsonb_build_object('outcome', 'lost');
        end if;

        select c.*
          into v_checkpoint
          from public.agent_run_checkpoints c
         where c.organization_id = p_organization_id
           and c.run_id = p_run_id
         for update;

        if not found
           or v_checkpoint.checkpoint_version <> v_prior.expected_checkpoint_version
           or v_checkpoint.state <> 'running'
           or v_checkpoint.snapshot->>'state' is distinct from 'running'
           or v_checkpoint.snapshot->>'version' is distinct from (v_prior.expected_snapshot_version + 1)::text then
            return jsonb_build_object('outcome', 'lost');
        end if;

        return jsonb_build_object(
            'outcome', 'acquired',
            'worker_id', v_lease.worker_id,
            'lease_token', v_lease.lease_token,
            'expires_at', v_lease.expires_at,
            'checkpoint_version', v_prior.expected_checkpoint_version,
            'snapshot', v_checkpoint.snapshot,
            'replayed', true
        );
    end if;

    -- Resume is actor-owned only. Managers may cancel another user's run, but
    -- cannot resume it as that user. Approval waits are excluded from this RPC.
    if v_run.user_id is distinct from p_actor_id
       or v_run.request_id <> p_request_id::text
       or v_run.status not in ('waiting_for_user', 'paused')
       or not exists (
            select 1
              from public.organization_members m
             where m.organization_id = p_organization_id
               and m.user_id = p_actor_id
               and m.status = 'active'
       ) then
        return jsonb_build_object('outcome', 'not_claimable');
    end if;

    select c.*
      into v_checkpoint
      from public.agent_run_checkpoints c
     where c.organization_id = p_organization_id
       and c.run_id = p_run_id
     for update;

    if not found
       or v_checkpoint.actor_id <> p_actor_id
       or v_checkpoint.request_id <> p_request_id::text
       or v_checkpoint.state <> v_run.status
       or v_checkpoint.checkpoint_version <> p_expected_checkpoint_version
       or v_checkpoint.snapshot->>'version' is distinct from p_expected_snapshot_version::text
       or v_checkpoint.snapshot->>'checkpoint_version' is distinct from p_expected_checkpoint_version::text then
        return jsonb_build_object('outcome', 'not_claimable');
    end if;

    v_token := gen_random_uuid();
    v_expires_at := now() + make_interval(secs => p_lease_seconds);

    update public.agent_run_leases
       set worker_id = btrim(p_worker_id),
           lease_token = v_token,
           expires_at = v_expires_at,
           heartbeat_at = now(),
           updated_at = now()
     where organization_id = p_organization_id
       and run_id = p_run_id
       and expires_at <= now()
    returning * into v_lease;

    if not found then
        return jsonb_build_object('outcome', 'busy');
    end if;

    v_snapshot := jsonb_set(
        jsonb_set(
            jsonb_set(v_checkpoint.snapshot, '{state}', '"running"'::jsonb),
            '{version}',
            to_jsonb(p_expected_snapshot_version + 1)
        ),
        '{updated_at}',
        to_jsonb(now())
    );

    update public.agent_run_checkpoints
       set state = 'running',
           snapshot = v_snapshot,
           updated_at = now()
     where organization_id = p_organization_id
       and run_id = p_run_id
       and checkpoint_version = p_expected_checkpoint_version;

    if not found then
        raise exception 'Checkpoint changed during resume'
            using errcode = '40001';
    end if;

    update public.agent_runs
       set status = 'running'
     where organization_id = p_organization_id
       and id = p_run_id
       and status in ('waiting_for_user', 'paused');

    if not found then
        raise exception 'Run status changed during resume'
            using errcode = '40001';
    end if;

    insert into public.agent_run_resume_requests (
        organization_id, idempotency_key, run_id, actor_id, request_id,
        worker_id, lease_seconds, expected_checkpoint_version, expected_snapshot_version,
        request_fingerprint, lease_token, lease_expires_at
    ) values (
        p_organization_id, btrim(p_idempotency_key), p_run_id, p_actor_id,
        p_request_id::text, btrim(p_worker_id), p_lease_seconds, p_expected_checkpoint_version,
        p_expected_snapshot_version, v_fingerprint, v_token, v_expires_at
    );

    insert into public.audit_events (
        organization_id, actor_user_id, event_type, target_type, target_id,
        outcome, trace_id, details
    ) values (
        p_organization_id, p_actor_id, 'agent_run.resumed', 'agent_run',
        p_run_id::text, 'success', p_request_id::text,
        jsonb_build_object(
            'checkpoint_version', p_expected_checkpoint_version,
            'snapshot_version', p_expected_snapshot_version + 1,
            'idempotency_key', btrim(p_idempotency_key),
            'worker_id', btrim(p_worker_id)
        )
    );

    return jsonb_build_object(
        'outcome', 'acquired',
        'worker_id', v_lease.worker_id,
        'lease_token', v_lease.lease_token,
        'expires_at', v_lease.expires_at,
        'checkpoint_version', p_expected_checkpoint_version,
        'snapshot', v_snapshot,
        'replayed', false
    );
end;
$$;

revoke all on function public.resume_agent_run(
    uuid, uuid, uuid, uuid, text, integer, integer, integer, text
) from public, anon, authenticated;
grant execute on function public.resume_agent_run(
    uuid, uuid, uuid, uuid, text, integer, integer, integer, text
) to service_role;

comment on function public.resume_agent_run(
    uuid, uuid, uuid, uuid, text, integer, integer, integer, text
) is
    'Resumes actor-owned waiting/paused runs with checkpoint version fencing, idempotency, a fresh lease token, and an atomic audit event. Approval waits must use the approval gate.';

commit;
