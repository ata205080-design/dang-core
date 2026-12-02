begin;

insert into public.organizations (id)
values
    ('71000000-0000-4000-8000-000000000001'),
    ('71000000-0000-4000-8000-000000000002');

insert into public.agent_runs (
    id, organization_id, request_id, status, created_at
) values
    ('72000000-0000-4000-8000-000000000001',
     '71000000-0000-4000-8000-000000000001',
     'recovery-no-lease', 'queued', '2026-01-01T00:00:01Z'),
    ('72000000-0000-4000-8000-000000000002',
     '71000000-0000-4000-8000-000000000001',
     'recovery-expired-lease', 'running', '2026-01-01T00:00:02Z'),
    ('72000000-0000-4000-8000-000000000003',
     '71000000-0000-4000-8000-000000000002',
     'recovery-active-lease', 'running', '2026-01-01T00:00:03Z'),
    ('72000000-0000-4000-8000-000000000004',
     '71000000-0000-4000-8000-000000000002',
     'recovery-terminal', 'succeeded', '2026-01-01T00:00:04Z');

insert into public.agent_run_leases (
    organization_id, run_id, worker_id, lease_token, expires_at
) values
    ('71000000-0000-4000-8000-000000000001',
     '72000000-0000-4000-8000-000000000002',
     'expired-worker', '73000000-0000-4000-8000-000000000002',
     now() - interval '1 minute'),
    ('71000000-0000-4000-8000-000000000002',
     '72000000-0000-4000-8000-000000000003',
     'active-worker', '73000000-0000-4000-8000-000000000003',
     now() + interval '5 minutes');

do $privileges$
declare
    v_function oid := 'public.list_recoverable_agent_runs(integer)'::regprocedure;
    v_public_execute boolean;
begin
    if not has_function_privilege('service_role', v_function, 'EXECUTE') then
        raise exception 'service_role must execute recovery candidate discovery';
    end if;
    if has_function_privilege('anon', v_function, 'EXECUTE') then
        raise exception 'anon must not execute recovery candidate discovery';
    end if;
    if has_function_privilege('authenticated', v_function, 'EXECUTE') then
        raise exception 'authenticated must not execute recovery candidate discovery';
    end if;

    select exists (
        select 1
        from aclexplode(coalesce(
            (select proacl from pg_proc where oid = v_function),
            acldefault('f', (select proowner from pg_proc where oid = v_function))
        )) acl
        where acl.grantee = 0
          and acl.privilege_type = 'EXECUTE'
    ) into v_public_execute;

    if v_public_execute then
        raise exception 'PUBLIC must not execute recovery candidate discovery';
    end if;
end;
$privileges$;

set local role service_role;

do $candidates$
declare
    v_rows record;
    v_count integer := 0;
    v_seen_no_lease boolean := false;
    v_seen_expired boolean := false;
    v_seen_active boolean := false;
    v_seen_terminal boolean := false;
    v_first_run uuid;
begin
    for v_rows in
        select * from public.list_recoverable_agent_runs(100)
    loop
        v_count := v_count + 1;
        if v_rows.run_id = '72000000-0000-4000-8000-000000000001'::uuid then
            v_seen_no_lease := true;
        elsif v_rows.run_id = '72000000-0000-4000-8000-000000000002'::uuid then
            v_seen_expired := true;
        elsif v_rows.run_id = '72000000-0000-4000-8000-000000000003'::uuid then
            v_seen_active := true;
        elsif v_rows.run_id = '72000000-0000-4000-8000-000000000004'::uuid then
            v_seen_terminal := true;
        end if;
    end loop;

    if v_count <> 2 or not v_seen_no_lease or not v_seen_expired
       or v_seen_active or v_seen_terminal then
        raise exception 'Recovery candidate filter returned an unexpected set';
    end if;

    select run_id into v_first_run
      from public.list_recoverable_agent_runs(1);
    if v_first_run <> '72000000-0000-4000-8000-000000000001'::uuid then
        raise exception 'Recovery candidate limit/order contract failed';
    end if;

    begin
        perform * from public.list_recoverable_agent_runs(0);
        raise exception 'Zero recovery candidate limit unexpectedly succeeded';
    exception
        when raise_exception then
            if sqlerrm = 'Zero recovery candidate limit unexpectedly succeeded' then
                raise;
            end if;
    end;
end;
$candidates$;

reset role;
set local role anon;
do $anon_denied$
begin
    begin
        perform * from public.list_recoverable_agent_runs(10);
        raise exception 'anon unexpectedly executed service-only recovery RPC';
    exception
        when insufficient_privilege then null;
    end;
end;
$anon_denied$;

reset role;
set local role authenticated;
do $authenticated_denied$
begin
    begin
        perform * from public.list_recoverable_agent_runs(10);
        raise exception 'authenticated unexpectedly executed service-only recovery RPC';
    exception
        when insufficient_privilege then null;
    end;
end;
$authenticated_denied$;

rollback;
