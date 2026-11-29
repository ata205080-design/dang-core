-- Serialize step writes with lease handoff and evaluate lease expiry at wall-clock time.
-- Source-only migration. Do not apply without explicit deployment approval.
begin;

do $$
begin
    if to_regclass('public.agent_runs') is null
       or to_regclass('public.agent_run_leases') is null
       or to_regclass('public.agent_run_steps') is null
       or to_regprocedure('public.claim_agent_run(uuid,uuid,text,integer)') is null
       or to_regprocedure('public.renew_agent_run_lease(uuid,uuid,text,uuid,integer)') is null
       or to_regprocedure('public.release_agent_run_lease(uuid,uuid,text,uuid)') is null
       or to_regprocedure('public.list_recoverable_agent_runs(integer)') is null
       or to_regprocedure('private.enforce_agent_run_step_lease()') is null
       or not exists (
           select 1
             from pg_trigger t
             join pg_class c on c.oid = t.tgrelid
             join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = 'public'
              and c.relname = 'agent_run_steps'
              and t.tgname = 'agent_run_steps_require_active_lease'
              and t.tgfoid = to_regprocedure('private.enforce_agent_run_step_lease()')
              and t.tgenabled <> 'D'
              and not t.tgisinternal
       ) then
        raise exception 'Run lease fencing prerequisites are missing; recover and verify the canonical baseline and preceding migrations first';
    end if;
end;
$$;

-- Lock the lease row while validating it. This serializes a step transition
-- against claim/takeover and renewal, preventing an old worker from committing
-- a step write after a new owner has rotated the fencing token.
create or replace function private.enforce_agent_run_step_lease()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
declare
    v_expires_at timestamptz;
begin
    if tg_op = 'UPDATE'
       or new.status in ('running', 'awaiting_approval', 'succeeded', 'failed', 'skipped') then
        select l.expires_at
          into v_expires_at
          from public.agent_run_leases l
         where l.organization_id = new.organization_id
           and l.run_id = new.run_id
           and l.lease_token = new.lease_token
         for update;

        -- Evaluate wall-clock expiry only after the row lock is acquired.
        if not found or v_expires_at <= clock_timestamp() then
            raise exception 'Active run lease required for this step transition'
                using errcode = '42501';
        end if;
    end if;
    return new;
end;
$$;

-- A claim that waits on a row lock must evaluate expiry after it obtains the
-- lock, not against transaction-start time (now()).
create or replace function public.claim_agent_run(
    p_organization_id uuid,
    p_run_id uuid,
    p_worker_id text,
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
        organization_id, run_id, worker_id, lease_token, expires_at,
        heartbeat_at, updated_at
    ) values (
        p_organization_id, p_run_id, btrim(p_worker_id), gen_random_uuid(),
        clock_timestamp() + make_interval(secs => p_lease_seconds),
        clock_timestamp(), clock_timestamp()
    )
    on conflict (organization_id, run_id) do update
       set worker_id = excluded.worker_id,
           lease_token = gen_random_uuid(),
           expires_at = excluded.expires_at,
           heartbeat_at = clock_timestamp(),
           updated_at = clock_timestamp()
     where public.agent_run_leases.expires_at <= clock_timestamp()
    returning * into v_lease;

    if not found then
        return jsonb_build_object('outcome', 'busy');
    end if;

    update public.agent_runs
       set status = 'running'
     where id = p_run_id and organization_id = p_organization_id
       and status in ('queued', 'running');

    return jsonb_build_object(
        'outcome', 'acquired',
        'worker_id', v_lease.worker_id,
        'lease_token', v_lease.lease_token,
        'expires_at', v_lease.expires_at
    );
end;
$$;

create or replace function public.renew_agent_run_lease(
    p_organization_id uuid,
    p_run_id uuid,
    p_worker_id text,
    p_lease_token uuid,
    p_lease_seconds integer default 60
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_lease public.agent_run_leases%rowtype;
begin
    if p_lease_seconds < 15 or p_lease_seconds > 300
       or length(btrim(coalesce(p_worker_id, ''))) not between 1 and 128 then
        raise exception 'Invalid run lease renewal request';
    end if;

    update public.agent_run_leases
       set expires_at = clock_timestamp() + make_interval(secs => p_lease_seconds),
           heartbeat_at = clock_timestamp(),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and run_id = p_run_id
       and worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and expires_at > clock_timestamp()
    returning * into v_lease;

    if not found then
        return jsonb_build_object('outcome', 'lost');
    end if;

    return jsonb_build_object(
        'outcome', 'acquired',
        'worker_id', v_lease.worker_id,
        'lease_token', v_lease.lease_token,
        'expires_at', v_lease.expires_at
    );
end;
$$;

create or replace function public.release_agent_run_lease(
    p_organization_id uuid,
    p_run_id uuid,
    p_worker_id text,
    p_lease_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
    update public.agent_run_leases
       set expires_at = clock_timestamp(),
           heartbeat_at = clock_timestamp(),
           updated_at = clock_timestamp()
     where organization_id = p_organization_id
       and run_id = p_run_id
       and worker_id = btrim(p_worker_id)
       and lease_token = p_lease_token
       and expires_at > clock_timestamp();
    return found;
end;
$$;

-- Candidate discovery uses the same wall-clock expiry semantics. This is
-- advisory discovery only; claim_agent_run remains the atomic authority.
create or replace function public.list_recoverable_agent_runs(
    p_limit integer default 25
)
returns table (
    organization_id uuid,
    run_id uuid
)
language plpgsql
security definer
set search_path = ''
as $$
begin
    if p_limit < 1 or p_limit > 100 then
        raise exception 'Invalid recovery candidate limit';
    end if;

    return query
    select r.organization_id, r.id as run_id
      from public.agent_runs as r
      left join public.agent_run_leases as l
        on l.organization_id = r.organization_id
       and l.run_id = r.id
     where r.status in ('queued', 'running')
       and (l.run_id is null or l.expires_at <= clock_timestamp())
     order by r.created_at asc, r.id asc
     limit p_limit;
end;
$$;

revoke all on function public.list_recoverable_agent_runs(integer) from public, anon, authenticated;
grant execute on function public.list_recoverable_agent_runs(integer) to service_role;

revoke all on function private.enforce_agent_run_step_lease() from public, anon, authenticated;
revoke all on function public.claim_agent_run(uuid, uuid, text, integer) from public, anon, authenticated;
revoke all on function public.renew_agent_run_lease(uuid, uuid, text, uuid, integer) from public, anon, authenticated;
revoke all on function public.release_agent_run_lease(uuid, uuid, text, uuid) from public, anon, authenticated;
grant execute on function public.claim_agent_run(uuid, uuid, text, integer) to service_role;
grant execute on function public.renew_agent_run_lease(uuid, uuid, text, uuid, integer) to service_role;
grant execute on function public.release_agent_run_lease(uuid, uuid, text, uuid) to service_role;

commit;
