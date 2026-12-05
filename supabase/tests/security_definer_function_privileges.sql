begin;

-- Catalog-level audit for the complete disposable migration chain.
-- This verifies effective anon/PUBLIC access, migration ownership and fixed
-- function search_path settings for every application SECURITY DEFINER routine.
do $security_definer_audit$
declare
    v_function record;
    v_search_path text;
    v_public_execute boolean;
    v_count integer := 0;
    v_expected_owner oid;
begin
    select oid into v_expected_owner from pg_roles where rolname = current_user;

    for v_function in
        select p.oid, n.nspname, p.proname,
               pg_get_function_identity_arguments(p.oid) as identity_arguments,
               p.proowner, p.proconfig, p.proacl
          from pg_proc p
          join pg_namespace n on n.oid = p.pronamespace
         where n.nspname in ('public', 'private')
           and p.prosecdef
         order by n.nspname, p.proname, pg_get_function_identity_arguments(p.oid)
    loop
        v_count := v_count + 1;

        if v_function.proowner <> v_expected_owner then
            raise exception 'SECURITY DEFINER owner mismatch: %.%(%)',
                v_function.nspname, v_function.proname, v_function.identity_arguments;
        end if;

        select replace(replace(split_part(setting, '=', 2), '"', ''), ' ', '')
          into v_search_path
          from unnest(coalesce(v_function.proconfig, array[]::text[])) as config(setting)
         where config.setting like 'search_path=%'
         limit 1;

        if v_search_path is null then
            raise exception 'SECURITY DEFINER function lacks fixed search_path: %.%(%)',
                v_function.nspname, v_function.proname, v_function.identity_arguments;
        end if;
        if position('$user' in v_search_path) > 0
           or position('pg_temp' in v_search_path) > 0 then
            raise exception 'SECURITY DEFINER function has dynamic/temporary search_path: %.%(%)',
                v_function.nspname, v_function.proname, v_function.identity_arguments;
        end if;

        if has_function_privilege('anon', v_function.oid, 'EXECUTE') then
            raise exception 'anon has effective EXECUTE on SECURITY DEFINER function: %.%(%)',
                v_function.nspname, v_function.proname, v_function.identity_arguments;
        end if;

        select exists (
            select 1
              from aclexplode(coalesce(
                  v_function.proacl,
                  acldefault('f', v_function.proowner)
              )) acl
             where acl.grantee = 0
               and acl.privilege_type = 'EXECUTE'
        ) into v_public_execute;

        if v_public_execute then
            raise exception 'PUBLIC has EXECUTE on SECURITY DEFINER function: %.%(%)',
                v_function.nspname, v_function.proname, v_function.identity_arguments;
        end if;

        raise notice 'FUNCTION_ACL: %.%(%) authenticated=% service_role=%',
            v_function.nspname,
            v_function.proname,
            v_function.identity_arguments,
            has_function_privilege('authenticated', v_function.oid, 'EXECUTE'),
            has_function_privilege('service_role', v_function.oid, 'EXECUTE');
    end loop;

    if v_count <> 75 then
        raise exception 'Expected 75 application SECURITY DEFINER functions, found %', v_count;
    end if;

    raise notice 'Verified % application SECURITY DEFINER functions: owner, search_path, anon and PUBLIC ACLs.',
        v_count;
end;
$security_definer_audit$;

-- Pin the intended effective grants for the highest-risk trusted RPCs.
-- These are deliberately checked after the complete disposable migration sequence.
do $trusted_rpc_acl$
declare
    v_expected record;
    v_function_oid oid;
    v_service_role_execute boolean;
    v_authenticated_execute boolean;
begin
    for v_expected in
        select *
          from (values
            ('private.can_manage_org_billing(uuid)', false, false),
            ('private.has_org_role(uuid, text[])', true, true),
            ('private.is_org_member(uuid)', true, true),
            ('private.has_firebase_org_role(text, uuid, text[])', false, false),
            ('private.is_firebase_org_member(text, uuid)', false, false),
            ('public.resolve_firebase_chat_membership(text, uuid)', true, false),
            ('public.resolve_firebase_supabase_user_id(text)', true, false),
            ('public.list_firebase_membership_events(text, uuid, integer, integer)', true, false),
            ('public.list_firebase_org_members(text, uuid, integer, integer)', true, false),
            ('public.list_firebase_org_invites(text, uuid, integer, integer)', true, false),
            ('public.provision_firebase_org_member(text, uuid, text, text)', true, false),
            ('public.set_firebase_org_member_role(text, uuid, text, text)', true, false),
            ('public.set_firebase_org_member_status(text, uuid, text, text)', true, false),
            ('public.create_firebase_org_invite(text, uuid, text, text, timestamp with time zone)', true, false),
            ('public.accept_firebase_org_invite(text, text)', true, false),
            ('public.revoke_firebase_org_invite(text, uuid, uuid)', true, false),
            ('public.create_firebase_identity_link_challenge(text, uuid, text, timestamp with time zone)', true, false),
            ('public.complete_firebase_identity_link(text, text)', true, false),
            ('public.accept_agent_operation(uuid, uuid, text, text, smallint, text, text, jsonb, integer)', true, false),
            ('public.append_agent_assistant_message(uuid, uuid, uuid, uuid, text)', true, false),
            ('public.append_agent_message(uuid, uuid, uuid, text, text)', false, true),
            ('public.apply_google_play_rtdn(text, text, text, text, timestamp with time zone, boolean, text, timestamp with time zone)', true, false),
            ('public.apply_google_play_subscription(uuid, text, text, text, text, timestamp with time zone, boolean, text, text)', true, false),
            ('public.apply_google_play_subscription_replacement(uuid, text, text, text, text, text, timestamp with time zone, boolean, text, text, timestamp with time zone, boolean, timestamp with time zone)', true, false),
            ('public.apply_apple_subscription(uuid, text, text, text, text, timestamp with time zone, boolean, text)', true, true),
            ('public.resolve_apple_subscription_binding(text)', true, false),
            ('public.begin_account_deletion_finalization(uuid, uuid)', true, false),
            ('public.claim_account_deletion_request()', true, false),
            ('public.claim_agent_operation(uuid, uuid, text, integer)', true, false),
            ('public.claim_agent_outbox(text, integer, integer)', true, false),
            ('public.claim_agent_run(uuid, uuid, text, integer)', true, false),
            ('public.claim_knowledge_ingestion_jobs(text, integer, integer)', true, false),
            ('public.complete_account_deletion_finalization(uuid, uuid)', true, false),
            ('public.complete_agent_operation(uuid, uuid, uuid, bigint, text, jsonb, text, integer)', true, false),
            ('public.complete_agent_outbox(uuid, uuid)', true, false),
            ('public.complete_agent_run(uuid, uuid, text, uuid, text, text, text)', true, false),
            ('public.complete_execution_idempotency(uuid, text, text, uuid, text, jsonb)', true, false),
            ('public.complete_knowledge_ingestion_job(uuid, uuid)', true, false),
            ('public.create_agent_conversation(uuid, uuid, text)', false, true),
            ('public.create_approval_request(uuid, text, uuid, text, text, text, timestamp with time zone, jsonb)', true, false),
            ('public.create_or_get_agent_run(uuid, uuid, uuid, text)', true, false),
            ('public.decide_approval_request(uuid, text, text)', false, true),
            ('public.enqueue_knowledge_ingestion(uuid, uuid)', false, true),
            ('public.fail_agent_outbox(uuid, uuid, text, integer, integer)', true, false),
            ('public.fail_knowledge_ingestion_job(uuid, uuid, text, boolean)', true, false),
            ('public.get_account_deletion_request()', false, true),
            ('public.get_agent_operation_status(uuid, uuid)', false, true),
            ('public.get_agent_run_resume_state(uuid, uuid)', true, false),
            ('public.get_approved_approval_execution_snapshot(uuid, uuid, uuid, text, text, text)', true, false),
            ('public.get_knowledge_document_status(uuid, uuid)', false, true),
            ('public.inspect_account_deletion_preconditions(uuid)', true, false),
            ('public.inventory_account_deletion_resource(uuid, text)', true, false),
            ('public.list_account_deletion_manual_review()', true, false),
            ('public.list_pending_approval_requests(integer, integer)', false, true),
            ('public.list_recoverable_agent_runs(integer)', true, false),
            ('public.mutate_account_deletion_resource(uuid, text, integer, text)', false, false),
            ('public.mutate_account_deletion_resource_fenced(uuid, uuid, uuid, text, integer, text)', true, false),
            ('public.reconcile_expired_agent_operations(integer)', true, false),
            ('public.record_agent_run_step(uuid, uuid, integer, text, text, text, text, jsonb, jsonb, text, text, uuid, text)', true, false),
            ('public.record_billing_usage(uuid, text, text, numeric, text, text, text, jsonb)', true, false),
            ('public.recover_account_deletion_finalization()', true, false),
            ('public.release_agent_run_lease(uuid, uuid, text, uuid)', true, false),
            ('public.renew_account_deletion_lease(uuid, uuid)', true, false),
            ('public.renew_agent_operation_lease(uuid, uuid, text, uuid, bigint, integer)', true, false),
            ('public.renew_agent_outbox_lease(uuid, uuid, integer)', true, false),
            ('public.renew_agent_run_lease(uuid, uuid, text, uuid, integer)', true, false),
            ('public.request_account_deletion()', false, true),
            ('public.reserve_execution_idempotency(uuid, text, text, text)', true, false),
            ('public.resolve_google_play_subscription_binding(text, text)', true, false),
            ('public.resolve_google_play_token_predecessor(text)', true, false),
            ('public.resolve_unknown_agent_operation(uuid, uuid, uuid, text, jsonb, text)', true, false),
            ('public.resume_agent_run(uuid, uuid, uuid, uuid, text, integer, integer, integer, text)', true, false),
            ('public.retry_account_deletion_request(uuid, uuid, text, boolean)', true, false),
            ('public.suspend_agent_run(uuid, uuid, uuid, uuid, text, uuid, text, integer, jsonb)', true, false),
            ('public.verify_account_deletion_resource(uuid, text)', true, false)
          ) as expected(signature, service_role_execute, authenticated_execute)
    loop
        v_function_oid := to_regprocedure(v_expected.signature);
        if v_function_oid is null then
            raise exception 'Expected trusted RPC is missing: %', v_expected.signature;
        end if;

        v_service_role_execute := has_function_privilege(
            'service_role', v_function_oid, 'EXECUTE'
        );
        v_authenticated_execute := has_function_privilege(
            'authenticated', v_function_oid, 'EXECUTE'
        );

        if v_service_role_execute is distinct from v_expected.service_role_execute then
            raise exception 'Unexpected service_role EXECUTE on %: expected %, got %',
                v_expected.signature, v_expected.service_role_execute, v_service_role_execute;
        end if;
        if v_authenticated_execute is distinct from v_expected.authenticated_execute then
            raise exception 'Unexpected authenticated EXECUTE on %: expected %, got %',
                v_expected.signature, v_expected.authenticated_execute, v_authenticated_execute;
        end if;
    end loop;

    raise notice 'Verified effective service_role/authenticated grants for all 75 SECURITY DEFINER functions.';
end;
$trusted_rpc_acl$;

rollback;
