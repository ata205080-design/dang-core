-- Transactional audit coverage for approval request creation.
-- Run only against the disposable PostgreSQL database used by CI.

begin;

do $$
declare
    v_org_id uuid := 'a1000000-0000-4000-8000-000000000001';
    v_requester_id uuid := 'a2000000-0000-4000-8000-000000000001';
    v_approval_id uuid;
    v_retry_id uuid;
    v_audit_count bigint;
    v_before_rollback bigint;
begin
    insert into auth.users (id) values (v_requester_id);
    insert into public.organizations (id, created_by)
    values (v_org_id, v_requester_id);
    insert into public.agent_runs (
        organization_id, request_id, user_id, status
    ) values (
        v_org_id, 'approval-audit-request-1', v_requester_id, 'awaiting_approval'
    );

    v_approval_id := public.create_approval_request(
        v_org_id,
        'approval-audit-request-1',
        v_requester_id,
        'inventory.update',
        '1',
        repeat('a', 64),
        now() + interval '30 minutes'
    );

    v_retry_id := public.create_approval_request(
        v_org_id,
        'approval-audit-request-1',
        v_requester_id,
        'inventory.update',
        '1',
        repeat('a', 64),
        now() + interval '30 minutes'
    );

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

    insert into public.agent_runs (
        organization_id, request_id, user_id, status
    ) values (
        v_org_id, 'approval-audit-rollback', v_requester_id, 'awaiting_approval'
    );

    select count(*) into v_before_rollback from public.audit_events;

    begin
        perform public.create_approval_request(
            v_org_id,
            'approval-audit-rollback',
            v_requester_id,
            'inventory.delete',
            '1',
            repeat('b', 64),
            now() + interval '30 minutes'
        );
        raise exception 'intentional rollback sentinel';
    exception
        when others then
            if sqlerrm <> 'intentional rollback sentinel' then
                raise;
            end if;
    end;

    if exists (
        select 1
          from public.approval_requests
         where organization_id = v_org_id
           and request_id = 'approval-audit-rollback'
    ) then
        raise exception 'Approval row survived rollback unexpectedly';
    end if;

    if (select count(*) from public.audit_events) <> v_before_rollback then
        raise exception 'Audit event survived approval transaction rollback';
    end if;
end;
$$;

rollback;
