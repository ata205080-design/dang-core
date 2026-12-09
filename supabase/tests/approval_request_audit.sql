-- Transactional audit coverage for the final 8-argument approval RPC.
-- Runs only against the disposable PostgreSQL database used by CI.

begin;

do $$
declare
    v_org_id uuid := 'a1000000-0000-4000-8000-000000000001';
    v_requester_id uuid := 'a2000000-0000-4000-8000-000000000001';
    v_approval_id uuid;
    v_retry_id uuid;
    v_audit_count bigint;
    v_snapshot jsonb := jsonb_build_object(
        'tool_id', 'inventory.update',
        'tool_version', '1',
        'arguments', jsonb_build_object('quantity', 2),
        'idempotency_key', 'approval-idempotency-key-001'
    );
begin
    insert into auth.users (id) values (v_requester_id);
    insert into public.organizations (id, created_by)
    values (v_org_id, v_requester_id);
    insert into public.agent_runs (
        organization_id, request_id, user_id, status
    ) values (
        v_org_id, 'approval-audit-request-1', v_requester_id, 'awaiting_approval'
    );

    set local role service_role;
    v_approval_id := public.create_approval_request(
        v_org_id, 'approval-audit-request-1', v_requester_id,
        'inventory.update', '1', repeat('a', 64),
        now() + interval '30 minutes', v_snapshot
    );
    v_retry_id := public.create_approval_request(
        v_org_id, 'approval-audit-request-1', v_requester_id,
        'inventory.update', '1', repeat('a', 64),
        now() + interval '30 minutes', v_snapshot
    );
    reset role;

    if v_approval_id <> v_retry_id then
        raise exception 'Idempotent approval retry returned a different ID';
    end if;

    select count(*) into v_audit_count
      from public.audit_events
     where organization_id = v_org_id
       and event_type = 'approval.requested'
       and target_id = v_approval_id::text;

    if v_audit_count <> 1 then
        raise exception 'Expected exactly one approval.requested event, got %', v_audit_count;
    end if;

    if not exists (
        select 1
          from public.audit_events
         where organization_id = v_org_id
           and actor_user_id = v_requester_id
           and event_type = 'approval.requested'
           and target_type = 'approval'
           and target_id = v_approval_id::text
           and outcome = 'success'
           and details = jsonb_build_object(
               'approval_id', v_approval_id::text,
               'status', 'pending'
           )
    ) then
        raise exception 'Approval request audit metadata is incomplete or unsafe';
    end if;

    if (select execution_snapshot from public.approval_execution_payloads
         where approval_id = v_approval_id) <> v_snapshot then
        raise exception 'Approval execution snapshot was not preserved';
    end if;

    insert into public.agent_runs (
        organization_id, request_id, user_id, status
    ) values (
        v_org_id, 'approval-audit-rollback', v_requester_id, 'awaiting_approval'
    );

    create function pg_temp.reject_approval_audit()
    returns trigger
    language plpgsql
    as $trigger$
    begin
        if new.event_type = 'approval.requested' then
            raise exception 'audit sink unavailable';
        end if;
        return new;
    end;
    $trigger$;

    create trigger reject_approval_audit
        before insert on public.audit_events
        for each row execute function pg_temp.reject_approval_audit();

    begin
        set local role service_role;
        perform public.create_approval_request(
            v_org_id, 'approval-audit-rollback', v_requester_id,
            'inventory.delete', '1', repeat('b', 64),
            now() + interval '30 minutes',
            jsonb_build_object(
                'tool_id', 'inventory.delete',
                'tool_version', '1',
                'arguments', jsonb_build_object('sku', 'x'),
                'idempotency_key', 'approval-rollback-key-001'
            )
        );
        reset role;
        raise exception 'audit sink failure was not propagated';
    exception
        when others then
            if sqlerrm <> 'audit sink unavailable' then
                raise;
            end if;
    end;

    drop trigger reject_approval_audit on public.audit_events;

    if exists (
        select 1 from public.approval_requests
         where organization_id = v_org_id
           and request_id = 'approval-audit-rollback'
    ) then
        raise exception 'Approval row survived audit failure rollback';
    end if;

    if exists (
        select 1 from public.approval_execution_payloads p
        join public.approval_requests a on a.id = p.approval_id
        where a.organization_id = v_org_id
          and a.request_id = 'approval-audit-rollback'
    ) then
        raise exception 'Execution snapshot survived audit failure rollback';
    end if;
end;
$$;

rollback;
