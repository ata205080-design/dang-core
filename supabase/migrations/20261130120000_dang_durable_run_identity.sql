-- Actor-bound, replay-safe durable run identity.
-- Additive only. This migration is exercised on disposable PostgreSQL in CI;
-- it is not applied to the canonical Supabase project.

begin;

alter table public.agent_runs
    add column request_fingerprint text;

alter table public.agent_runs
    add constraint agent_runs_request_fingerprint_format
    check (
        request_fingerprint is null
        or request_fingerprint ~ '^sha256:v[12]:[0-9a-f]{64}

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64}
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64}
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;

    );

create or replace function public.create_or_get_agent_run(
    p_organization_id uuid,
    p_actor_id uuid,
    p_request_id uuid,
    p_request_fingerprint text
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_run public.agent_runs%rowtype;
begin
    if p_organization_id is null
       or p_actor_id is null
       or p_request_id is null
       or p_request_fingerprint is null
       or p_request_fingerprint !~ '^sha256:v[12]:[0-9a-f]{64} then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
 then
        raise exception 'Invalid durable run identity input'
            using errcode = '22023';
    end if;

    if not exists (
        select 1
          from public.organization_members m
         where m.organization_id = p_organization_id
           and m.user_id = p_actor_id
           and m.status = 'active'
    ) then
        return jsonb_build_object('outcome', 'forbidden');
    end if;

    insert into public.agent_runs (
        organization_id, user_id, request_id, request_fingerprint, status
    ) values (
        p_organization_id, p_actor_id, p_request_id::text,
        p_request_fingerprint, 'queued'
    )
    on conflict (organization_id, request_id) do nothing
    returning * into v_run;

    if found then
        return jsonb_build_object(
            'outcome', 'created',
            'run_id', v_run.id,
            'organization_id', v_run.organization_id,
            'actor_id', v_run.user_id,
            'request_id', p_request_id,
            'request_fingerprint', v_run.request_fingerprint,
            'status', v_run.status
        );
    end if;

    select r.*
      into v_run
      from public.agent_runs r
     where r.organization_id = p_organization_id
       and r.request_id = p_request_id::text
     for update;

    if not found then
        return jsonb_build_object('outcome', 'not_found');
    end if;

    if v_run.user_id is distinct from p_actor_id
       or v_run.request_fingerprint is distinct from p_request_fingerprint then
        return jsonb_build_object('outcome', 'conflict');
    end if;

    return jsonb_build_object(
        'outcome', 'replayed',
        'run_id', v_run.id,
        'organization_id', v_run.organization_id,
        'actor_id', v_run.user_id,
        'request_id', p_request_id,
        'request_fingerprint', v_run.request_fingerprint,
        'status', v_run.status
    );
end;
$$;

revoke all on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.create_or_get_agent_run(uuid, uuid, uuid, text)
    to service_role;

comment on column public.agent_runs.request_fingerprint is
    'Versioned SHA-256 digest of canonical immutable request inputs; never raw prompt content.';
comment on function public.create_or_get_agent_run(uuid, uuid, uuid, text) is
    'Atomically creates or replays an actor-bound tenant run; service-role execution still validates active membership.';

commit;
