-- Actor-bound, fingerprinted AgentCore run acceptance.
-- Additive source migration. Do not apply to the live project without a separately
-- approved rollout; this migration is intended for disposable replay first.
begin;

alter table public.agent_runs
    add column request_fingerprint_version smallint,
    add column request_fingerprint text;

alter table public.agent_runs
    add constraint agent_runs_request_fingerprint_pair_check
    check (
        (request_fingerprint_version is null and request_fingerprint is null)
        or (
            request_fingerprint_version is not null
            and request_fingerprint is not null
            and request_fingerprint_version between 1 and 10
            and request_fingerprint ~ '^[a-f0-9]{64}
    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_user_id uuid,
    p_request_id uuid,
    p_request_fingerprint_version smallint,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run_id uuid;
    v_user_id uuid;
    v_fingerprint_version smallint;
    v_fingerprint text;
    v_status text;
begin
    if p_organization_id is null
       or p_actor_user_id is null
       or p_request_id is null
       or p_request_fingerprint_version is null
       or p_request_fingerprint_version not between 1 and 10
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^[a-f0-9]{64}$' then
        raise exception 'Invalid Agent run acceptance request'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_runs (
        organization_id,
        user_id,
        request_id,
        status,
        request_fingerprint_version,
        request_fingerprint
    ) values (
        p_organization_id,
        p_actor_user_id,
        p_request_id::text,
        'queued',
        p_request_fingerprint_version,
        p_request_fingerprint
    )
    on conflict (organization_id, request_id) do nothing
    returning id, status into v_run_id, v_status;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run_id,
            'status', v_status
        );
    end if;

    select r.id, r.user_id, r.request_fingerprint_version,
           r.request_fingerprint, r.status
      into v_run_id, v_user_id, v_fingerprint_version,
           v_fingerprint, v_status
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        raise exception 'Agent run conflict row disappeared'
            using errcode = '40001';
    end if;

    if v_user_id is distinct from p_actor_user_id then
        return jsonb_build_object('outcome', 'actor_conflict');
    end if;

    if v_fingerprint_version is distinct from p_request_fingerprint_version
       or v_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run_id,
        'status', v_status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, smallint, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, smallint, text)
    to service_role;

commit;

        )
    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_user_id uuid,
    p_request_id uuid,
    p_request_fingerprint_version smallint,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run_id uuid;
    v_user_id uuid;
    v_fingerprint_version smallint;
    v_fingerprint text;
    v_status text;
begin
    if p_organization_id is null
       or p_actor_user_id is null
       or p_request_id is null
       or p_request_fingerprint_version is null
       or p_request_fingerprint_version not between 1 and 10
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^[a-f0-9]{64}$' then
        raise exception 'Invalid Agent run acceptance request'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_user_id
           and m.status = 'active'
    ) then
        raise exception 'Actor is not an active organization member'
            using errcode = '42501';
    end if;

    insert into public.agent_runs (
        organization_id,
        user_id,
        request_id,
        status,
        request_fingerprint_version,
        request_fingerprint
    ) values (
        p_organization_id,
        p_actor_user_id,
        p_request_id::text,
        'queued',
        p_request_fingerprint_version,
        p_request_fingerprint
    )
    on conflict (organization_id, request_id) do nothing
    returning id, status into v_run_id, v_status;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run_id,
            'status', v_status
        );
    end if;

    select r.id, r.user_id, r.request_fingerprint_version,
           r.request_fingerprint, r.status
      into v_run_id, v_user_id, v_fingerprint_version,
           v_fingerprint, v_status
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        raise exception 'Agent run conflict row disappeared'
            using errcode = '40001';
    end if;

    if v_user_id is distinct from p_actor_user_id then
        return jsonb_build_object('outcome', 'actor_conflict');
    end if;

    if v_fingerprint_version is distinct from p_request_fingerprint_version
       or v_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run_id,
        'status', v_status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, smallint, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, smallint, text)
    to service_role;

commit;
