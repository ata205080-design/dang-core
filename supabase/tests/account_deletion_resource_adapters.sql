begin;

do $privileges$
declare
    v_inventory oid := 'public.inventory_account_deletion_resource(uuid,text)'::regprocedure;
    v_legacy oid := 'public.mutate_account_deletion_resource(uuid,text,integer,text)'::regprocedure;
    v_verify oid := 'public.verify_account_deletion_resource(uuid,text)'::regprocedure;
    v_fenced oid := 'public.mutate_account_deletion_resource_fenced(uuid,uuid,uuid,text,integer,text)'::regprocedure;
    v_public_execute boolean;
    v_owner_matches boolean;
    v_is_definer boolean;
    v_fixed_search_path boolean;
begin
    if not has_function_privilege('service_role', v_inventory, 'EXECUTE')
       or has_function_privilege('anon', v_inventory, 'EXECUTE')
       or has_function_privilege('authenticated', v_inventory, 'EXECUTE') then
        raise exception 'Account deletion inventory RPC grants are incorrect';
    end if;
    if not has_function_privilege('service_role', v_verify, 'EXECUTE')
       or has_function_privilege('anon', v_verify, 'EXECUTE')
       or has_function_privilege('authenticated', v_verify, 'EXECUTE') then
        raise exception 'Account deletion verification RPC grants are incorrect';
    end if;
    if has_function_privilege('service_role', v_legacy, 'EXECUTE')
       or has_function_privilege('anon', v_legacy, 'EXECUTE')
       or has_function_privilege('authenticated', v_legacy, 'EXECUTE') then
        raise exception 'Legacy unfenced account deletion mutation must be inaccessible';
    end if;
    if not has_function_privilege('service_role', v_fenced, 'EXECUTE')
       or has_function_privilege('anon', v_fenced, 'EXECUTE')
       or has_function_privilege('authenticated', v_fenced, 'EXECUTE') then
        raise exception 'Lease-fenced account deletion mutation grants are incorrect';
    end if;

    select
        p.proowner = (select oid from pg_roles where rolname = current_user),
        p.prosecdef,
        coalesce(p.proconfig, array[]::text[]) @> array['search_path=pg_catalog, public, auth']::text[],
        exists (
            select 1
              from aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) acl
             where acl.grantee = 0 and acl.privilege_type = 'EXECUTE'
        )
      into v_owner_matches, v_is_definer, v_fixed_search_path, v_public_execute
      from pg_proc p
     where p.oid = v_fenced;

    if not v_owner_matches or not v_is_definer or not v_fixed_search_path then
        raise exception 'Fenced account deletion RPC owner/definer/search_path contract failed';
    end if;
    if v_public_execute then
        raise exception 'PUBLIC must not execute fenced account deletion mutation';
    end if;
end;
$privileges$;


insert into auth.users (id) values
 ('11111111-1111-4111-8111-111111111111'),
 ('22222222-2222-4222-8222-222222222222')
on conflict (id) do nothing;

insert into public.organizations (id, created_by) values
 ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', '22222222-2222-4222-8222-222222222222');
insert into public.organization_members (organization_id, user_id, role, status) values
 ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', '11111111-1111-4111-8111-111111111111', 'viewer', 'active');
insert into public.profiles (id, display_name) values
 ('11111111-1111-4111-8111-111111111111', 'Disposable User');
insert into public.user_settings (user_id, settings) values
 ('11111111-1111-4111-8111-111111111111', '{"email":"private@example.invalid"}'::jsonb);
insert into public.agents (organization_id, name, slug, instructions, model_provider, model_name, created_by) values
 ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'Tenant Agent', 'tenant-agent', 'Keep tenant data', 'test', 'test-model', '11111111-1111-4111-8111-111111111111');
insert into public.knowledge_documents (id, organization_id, title, source_type, created_by) values
 ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'Tenant Knowledge', 'text', '11111111-1111-4111-8111-111111111111');
insert into public.agent_runs (organization_id, user_id, request_id, status, request_summary, result_summary, metadata) values
 ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', '11111111-1111-4111-8111-111111111111', 'request-1', 'succeeded', 'private request', 'private result', '{"email":"private@example.invalid"}'::jsonb);
insert into public.agent_runs (organization_id, user_id, request_id, status, request_summary, result_summary, metadata) values
 ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', '22222222-2222-4222-8222-222222222222', 'request-2', 'succeeded', 'other request', 'other result', '{}'::jsonb);

insert into public.approval_requests (
    organization_id, request_id, requester_id, approver_id, tool_key, tool_version,
    payload_fingerprint, status, expires_at, decided_at
) values (
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'request-1',
    '11111111-1111-4111-8111-111111111111', null, 'tool.pending', '1',
    repeat('a', 64), 'pending', now() - interval '30 minutes', null
), (
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'request-2',
    '22222222-2222-4222-8222-222222222222',
    '11111111-1111-4111-8111-111111111111', 'tool.approved', '1',
    repeat('b', 64), 'approved', now() + interval '30 minutes', now()
);

insert into public.approval_execution_payloads (approval_id, organization_id, execution_snapshot)
select id, organization_id,
       jsonb_build_object('tool_id', tool_key, 'arguments', jsonb_build_object('secret', 'private-tool-input'))
  from public.approval_requests
 where request_id in ('request-1', 'request-2');

insert into public.agent_operations (
    organization_id, actor_user_id, operation_type, idempotency_key,
    request_fingerprint_version, request_fingerprint, request_id,
    status, payload, completed_at
) values (
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    '11111111-1111-4111-8111-111111111111',
    'test.operation', 'deletion-idempotency-key-001',
    1, repeat('c', 64), 'request-1',
    'succeeded', '{"private":"operation payload"}'::jsonb, now()
);
insert into public.audit_events (organization_id, actor_user_id, event_type, target_type, target_id, details) values
 ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', '11111111-1111-4111-8111-111111111111', 'user.updated', 'user', '11111111-1111-4111-8111-111111111111', '{"email":"private@example.invalid"}'::jsonb);
insert into public.conversations (id, user_id, title, organization_id) values
 ('cccccccc-cccc-4ccc-8ccc-cccccccccccc', '11111111-1111-4111-8111-111111111111', 'Personal chat', null);
insert into public.messages (conversation_id, user_id, role, content) values
 ('cccccccc-cccc-4ccc-8ccc-cccccccccccc', '11111111-1111-4111-8111-111111111111', 'user', 'private message');

insert into public.account_deletion_requests (
    id, user_id, status, attempt_count, lease_token, lease_expires_at, next_attempt_at
) values (
    'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
    '11111111-1111-4111-8111-111111111111',
    'processing', 1, 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
    now() + interval '5 minutes', now()
);

set local role service_role;
select set_config('request.jwt.claim.role', 'service_role', true);
do $resource_adapters$
declare
    v_key text;
    v_expected_disposition text;
    v_inventory jsonb;
    v_count integer;
    v_affected integer;
    v_verified boolean;
begin
    for v_key, v_expected_disposition in
        select * from (values
            ('profile', 'delete'),
            ('user_settings', 'delete'),
            ('personal_conversations', 'delete'),
            ('organization_memberships', 'delete'),
            ('organization_ownership', 'retain'),
            ('organization_conversations', 'retain'),
            ('storage_ownership', 'retain'),
            ('agent_run_attribution', 'anonymize'),
            ('audit_actor_attribution', 'anonymize'),
            ('tenant_creator_attribution', 'anonymize'),
            ('approval_execution_payloads', 'delete'),
            ('approval_operation_identity', 'anonymize')
        ) as resources(resource_key, disposition)
    loop
        v_inventory := public.inventory_account_deletion_resource(
            '11111111-1111-4111-8111-111111111111', v_key
        );
        if v_inventory->>'disposition' <> v_expected_disposition then
            raise exception 'Unexpected disposition for %: %', v_key, v_inventory;
        end if;
        v_count := (v_inventory->>'record_count')::integer;
        if v_expected_disposition in ('delete', 'anonymize') then
            v_affected := public.mutate_account_deletion_resource_fenced(
                'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
                'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
                '11111111-1111-4111-8111-111111111111', v_key, v_count, v_expected_disposition
            );
            if v_affected <> v_count then
                raise exception 'Unexpected affected count for %: expected %, got %', v_key, v_count, v_affected;
            end if;

            -- Simulate a worker retry after the mutation committed but before
            -- its verification/result was persisted. Replaying every destructive
            -- adapter with its original inventory must be a no-op.
            v_affected := public.mutate_account_deletion_resource_fenced(
                'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
                'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
                '11111111-1111-4111-8111-111111111111', v_key, v_count, v_expected_disposition
            );
            if v_affected <> 0 then
                raise exception 'Repeated mutation for % was not idempotent: got %', v_key, v_affected;
            end if;

            -- Simulate a worker retry after the resource mutation committed but
            -- before its outcome/verification was durably recorded. Replaying
            -- every destructive adapter with the original inventory must be a
            -- no-op, not a second mutation or a cross-tenant side effect.
            v_affected := public.mutate_account_deletion_resource_fenced(
                'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
                'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
                '11111111-1111-4111-8111-111111111111', v_key, v_count, v_expected_disposition
            );
            if v_affected <> 0 then
                raise exception 'Repeated mutation for % was not idempotent: expected 0, got %', v_key, v_affected;
            end if;
        elsif v_count <> 0 then
            raise exception 'Retained resource % unexpectedly has records: %', v_key, v_inventory;
        end if;
        v_verified := public.verify_account_deletion_resource(
            '11111111-1111-4111-8111-111111111111', v_key
        );
        if v_verified is not true then
            raise exception 'Resource verification failed for %', v_key;
        end if;
    end loop;

    -- Mutations are idempotent when replayed with the original inventory count.
    if public.mutate_account_deletion_resource_fenced(
        'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
        'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
        '11111111-1111-4111-8111-111111111111', 'profile', 1, 'delete'
    ) <> 0 then
        raise exception 'Repeated profile deletion was not idempotent';
    end if;

    -- A stale worker token must never mutate resources after lease replacement.
    begin
        perform public.mutate_account_deletion_resource_fenced(
            'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
            'ffffffff-ffff-4fff-8fff-ffffffffffff',
            '11111111-1111-4111-8111-111111111111', 'profile', 1, 'delete'
        );
        raise exception 'Stale worker token unexpectedly mutated account resources';
    exception when insufficient_privilege then
        null;
    end;

    -- The correct token is also rejected after its lease expires.
    update public.account_deletion_requests
       set lease_expires_at = clock_timestamp() - interval '1 second'
     where id = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd';
    begin
        perform public.mutate_account_deletion_resource_fenced(
            'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
            'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
            '11111111-1111-4111-8111-111111111111', 'profile', 1, 'delete'
        );
        raise exception 'Expired worker lease unexpectedly mutated account resources';
    exception when insufficient_privilege then
        null;
    end;

    -- Direct postcondition reads run as the database owner; service_role only calls the RPCs.
    reset role;
    if exists (select 1 from public.profiles where id = '11111111-1111-4111-8111-111111111111') then
        raise exception 'Profile was not deleted';
    end if;
    if exists (select 1 from public.user_settings where user_id = '11111111-1111-4111-8111-111111111111') then
        raise exception 'User settings were not deleted';
    end if;
    if exists (select 1 from public.conversations where id = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc') then
        raise exception 'Personal conversation was not deleted';
    end if;
    if exists (select 1 from public.messages where conversation_id = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc') then
        raise exception 'Personal messages were not cascade-deleted';
    end if;
    if exists (select 1 from public.organization_members where user_id = '11111111-1111-4111-8111-111111111111') then
        raise exception 'Organization membership was not deleted';
    end if;
    if exists (
        select 1 from public.agent_runs
         where request_id = 'request-1'
           and (
                user_id = '11111111-1111-4111-8111-111111111111'
                or request_summary is not null
                or result_summary is not null
                or metadata->>'redacted' <> 'true'
           )
    ) then
        raise exception 'Target agent run attribution/payload was not anonymized';
    end if;
    if not exists (
        select 1 from public.agent_runs
         where request_id = 'request-2'
           and user_id = '22222222-2222-4222-8222-222222222222'
           and request_summary = 'other request'
    ) then
        raise exception 'Unrelated tenant run was changed by account deletion';
    end if;
    if exists (
        select 1 from public.audit_events
         where actor_user_id = '11111111-1111-4111-8111-111111111111'
            or target_id = '11111111-1111-4111-8111-111111111111'
            or details->>'redacted' <> 'true'
    ) then
        raise exception 'Audit actor/details were not anonymized';
    end if;
    if exists (select 1 from public.agents where created_by = '11111111-1111-4111-8111-111111111111')
       or exists (select 1 from public.knowledge_documents where created_by = '11111111-1111-4111-8111-111111111111') then
        raise exception 'Tenant creator attribution was not anonymized';
    end if;
    if exists (
        select 1 from public.approval_requests
         where requester_id = '11111111-1111-4111-8111-111111111111'
            or approver_id = '11111111-1111-4111-8111-111111111111'
    ) then
        raise exception 'Approval requester/approver identity was not redacted';
    end if;
    if not exists (
        select 1 from public.approval_requests
         where request_id = 'request-1'
           and status = 'cancelled'
           and requester_id is null
           and requester_redacted
    ) then
        raise exception 'Pending approval was not cancelled and requester-redacted';
    end if;
    if not exists (
        select 1 from public.approval_requests
         where request_id = 'request-2'
           and status = 'approved'
           and approver_id is null
           and approver_redacted
    ) then
        raise exception 'Approved history was not retained with approver redacted';
    end if;
    if exists (
        select 1 from public.approval_execution_payloads p
        join public.approval_requests a on a.id = p.approval_id
        where a.request_id in ('request-1', 'request-2')
    ) then
        raise exception 'Private approval execution snapshots were not purged';
    end if;
    if exists (
        select 1 from public.agent_operations
         where actor_user_id = '11111111-1111-4111-8111-111111111111'
    ) or not exists (
        select 1 from public.agent_operations
         where operation_type = 'test.operation'
           and actor_user_id is null
           and actor_redacted
    ) then
        raise exception 'Operation actor identity was not redacted';
    end if;
    if not exists (select 1 from public.organizations where id = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa') then
        raise exception 'Tenant organization was deleted unexpectedly';
    end if;
    if not exists (select 1 from public.agents where organization_id = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa')
       or not exists (select 1 from public.knowledge_documents where organization_id = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa') then
        raise exception 'Tenant-owned agent or knowledge document was deleted unexpectedly';
    end if;
end;
$resource_adapters$;

reset role;
rollback;
