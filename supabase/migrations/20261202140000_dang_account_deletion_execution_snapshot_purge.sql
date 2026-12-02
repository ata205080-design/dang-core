-- Remove private tool execution snapshots for the deleting identity.
-- Approval and operation audit rows remain; executable payloads do not.
begin;

create or replace function public.inventory_account_deletion_resource(
    p_user_id uuid,
    p_resource_key text
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public, auth, storage
as $function$
declare
    v_count integer := 0;
    v_creator_count integer := 0;
    v_last_owner_count integer := 0;
    v_user_storage_count integer := 0;
    v_unknown_storage_count integer := 0;
    v_disposition text;
    v_retention_basis text;
    v_block_reason text;
begin
    if auth.role() <> 'service_role' then
        raise exception 'Service role is required' using errcode = '42501';
    end if;
    if p_user_id is null or p_resource_key is null then
        raise exception 'User ID and resource key are required' using errcode = '22004';
    end if;
    if p_resource_key not in (
        'profile', 'user_settings', 'personal_conversations',
        'organization_memberships', 'organization_ownership',
        'organization_conversations', 'storage_ownership',
        'agent_run_attribution', 'audit_actor_attribution',
        'tenant_creator_attribution', 'approval_execution_payloads', 'approval_operation_identity'
    ) then
        raise exception 'Unknown account deletion resource' using errcode = '22023';
    end if;

    case p_resource_key
        when 'profile' then
            select count(*)::integer into v_count from public.profiles where id = p_user_id;
            v_disposition := 'delete';
        when 'user_settings' then
            select count(*)::integer into v_count from public.user_settings where user_id = p_user_id;
            v_disposition := 'delete';
        when 'personal_conversations' then
            select count(*)::integer into v_count
              from public.conversations
             where user_id = p_user_id and organization_id is null;
            v_disposition := 'delete';
        when 'organization_memberships' then
            select count(*)::integer into v_count
              from public.organization_members where user_id = p_user_id;
            v_disposition := 'delete';
        when 'organization_ownership' then
            select count(*)::integer into v_creator_count
              from public.organizations where created_by = p_user_id;
            select count(*)::integer into v_last_owner_count
              from public.organization_members m
             where m.user_id = p_user_id
               and m.role = 'owner'
               and not exists (
                    select 1 from public.organization_members successor
                     where successor.organization_id = m.organization_id
                       and successor.user_id <> p_user_id
                       and successor.role = 'owner'
                       and successor.status = 'active'
               );
            v_count := v_creator_count + v_last_owner_count;
            if v_count > 0 then
                v_disposition := 'block';
                v_block_reason := 'organization_creator_or_last_owner_transfer_required';
            else
                v_disposition := 'retain';
                v_retention_basis := 'tenant_ownership_preflight_clear';
            end if;
        when 'organization_conversations' then
            select count(*)::integer into v_count
              from public.conversations
             where user_id = p_user_id and organization_id is not null;
            if v_count > 0 then
                v_disposition := 'block';
                v_block_reason := 'organization_conversation_handoff_required';
            else
                v_disposition := 'retain';
                v_retention_basis := 'no_organization_conversations_attached';
            end if;
        when 'storage_ownership' then
            if to_regclass('storage.objects') is null
               or not exists (
                    select 1 from information_schema.columns
                     where table_schema = 'storage'
                       and table_name = 'objects'
                       and column_name in ('owner', 'owner_id')
               ) then
                v_count := 1;
                v_disposition := 'block';
                v_block_reason := 'storage_ownership_inventory_unavailable';
            else
                select count(*)::integer into v_user_storage_count
                  from storage.objects o
                 where coalesce(to_jsonb(o)->>'owner', '') = p_user_id::text
                    or coalesce(to_jsonb(o)->>'owner_id', '') = p_user_id::text;
                select count(*)::integer into v_unknown_storage_count
                  from storage.objects o
                 where coalesce(to_jsonb(o)->>'owner', '') = ''
                   and coalesce(to_jsonb(o)->>'owner_id', '') = '';
                v_count := v_user_storage_count + v_unknown_storage_count;
                if v_user_storage_count > 0 then
                    v_disposition := 'block';
                    v_block_reason := 'user_storage_object_handoff_required';
                elsif v_unknown_storage_count > 0 then
                    v_disposition := 'block';
                    v_block_reason := 'storage_object_ownership_unverified';
                else
                    v_disposition := 'retain';
                    v_retention_basis := 'storage_owner_inventory_clear';
                end if;
            end if;
        when 'agent_run_attribution' then
            select count(*)::integer into v_count from public.agent_runs where user_id = p_user_id;
            v_disposition := 'anonymize';
        when 'audit_actor_attribution' then
            select count(*)::integer into v_count from public.audit_events where actor_user_id = p_user_id;
            v_disposition := 'anonymize';
        when 'tenant_creator_attribution' then
            select count(*)::integer into v_count from public.agents where created_by = p_user_id;
            select v_count + count(*)::integer into v_count
              from public.knowledge_documents where created_by = p_user_id;
            v_disposition := 'anonymize';
        when 'approval_execution_payloads' then
            select count(*)::integer into v_count
              from public.approval_execution_payloads p
              join public.approval_requests a on a.id = p.approval_id
             where a.requester_id = p_user_id or a.approver_id = p_user_id;
            v_disposition := 'delete';
        when 'approval_operation_identity' then
            select count(*)::integer into v_count
              from public.approval_requests
             where requester_id = p_user_id or approver_id = p_user_id;
            select v_count + count(*)::integer into v_count
              from public.agent_operations where actor_user_id = p_user_id;
            select v_count + count(*)::integer into v_count
              from public.agent_outbox b
              join public.agent_operations o
                on o.id = b.operation_id
             where o.actor_user_id = p_user_id;
            v_disposition := 'anonymize';
    end case;

    return jsonb_build_object(
        'resource_key', p_resource_key,
        'record_count', v_count,
        'disposition', v_disposition,
        'retention_basis', v_retention_basis,
        'block_reason', v_block_reason
    );
end;
$function$;

create or replace function public.mutate_account_deletion_resource(
    p_user_id uuid,
    p_resource_key text,
    p_expected_count integer,
    p_disposition text
)
returns integer
language plpgsql
security definer
set search_path = pg_catalog, public, auth, storage
as $function$
declare
    v_inventory jsonb;
    v_preflight jsonb;
    v_count integer;
    v_affected integer := 0;
    v_part integer := 0;
begin
    if auth.role() <> 'service_role' then
        raise exception 'Service role is required' using errcode = '42501';
    end if;
    if p_user_id is null or p_resource_key is null or p_expected_count is null or p_expected_count < 0 then
        raise exception 'Invalid deletion mutation arguments' using errcode = '22023';
    end if;
    if p_disposition is null or p_disposition not in ('delete', 'anonymize') then
        raise exception 'Only delete or anonymize mutations are permitted' using errcode = '22023';
    end if;

    -- Recheck ownership, organization conversations, and Storage before every mutation.
    v_preflight := public.inspect_account_deletion_preconditions(p_user_id);
    if v_preflight->>'can_finalize' <> 'true' then
        raise exception 'Account deletion preconditions changed during execution' using errcode = '40001';
    end if;

    v_inventory := public.inventory_account_deletion_resource(p_user_id, p_resource_key);
    if v_inventory->>'disposition' <> p_disposition then
        raise exception 'Resource disposition does not permit this mutation' using errcode = '22023';
    end if;
    v_count := (v_inventory->>'record_count')::integer;
    if v_count > p_expected_count then
        raise exception 'Resource inventory increased during deletion' using errcode = '40001';
    end if;
    if v_count = 0 then
        return 0;
    end if;

    case p_resource_key
        when 'profile' then
            delete from public.profiles where id = p_user_id;
            get diagnostics v_affected = row_count;
        when 'user_settings' then
            delete from public.user_settings where user_id = p_user_id;
            get diagnostics v_affected = row_count;
        when 'personal_conversations' then
            delete from public.conversations
             where user_id = p_user_id and organization_id is null;
            get diagnostics v_affected = row_count;
        when 'organization_memberships' then
            delete from public.organization_members where user_id = p_user_id;
            get diagnostics v_affected = row_count;
        when 'agent_run_attribution' then
            update public.agent_runs
               set user_id = null,
                   request_summary = null,
                   result_summary = null,
                   metadata = jsonb_build_object('redacted', true, 'reason', 'account_deletion')
             where user_id = p_user_id;
            get diagnostics v_affected = row_count;
        when 'audit_actor_attribution' then
            update public.audit_events
               set actor_user_id = null,
                   target_id = case
                       when target_type = 'user' or target_id = p_user_id::text then null
                       else target_id
                   end,
                   details = jsonb_build_object('redacted', true, 'reason', 'account_deletion')
             where actor_user_id = p_user_id;
            get diagnostics v_affected = row_count;
        when 'tenant_creator_attribution' then
            update public.agents set created_by = null, updated_at = now() where created_by = p_user_id;
            get diagnostics v_affected = row_count;
            update public.knowledge_documents set created_by = null, updated_at = now() where created_by = p_user_id;
            get diagnostics v_part = row_count;
            v_affected := v_affected + v_part;
        when 'approval_execution_payloads' then
            delete from public.approval_execution_payloads p
             using public.approval_requests a
             where a.id = p.approval_id
               and (a.requester_id = p_user_id or a.approver_id = p_user_id);
            get diagnostics v_affected = row_count;
        when 'approval_operation_identity' then
            update public.approval_requests
               set requester_id = case when requester_id = p_user_id then null else requester_id end,
                   approver_id = case when approver_id = p_user_id then null else approver_id end,
                   updated_at = clock_timestamp()
             where requester_id = p_user_id or approver_id = p_user_id;
            get diagnostics v_affected = row_count;
            update public.agent_operations
               set actor_user_id = null,
                   payload = jsonb_build_object('redacted', true, 'reason', 'account_deletion'),
                   result = null,
                   updated_at = clock_timestamp()
             where actor_user_id = p_user_id;
            get diagnostics v_part = row_count;
            v_affected := v_affected + v_part;
            update public.agent_outbox b
               set payload = jsonb_build_object('redacted', true, 'reason', 'account_deletion'),
                   updated_at = clock_timestamp()
              from public.agent_operations o
             where o.id = b.operation_id
               and o.actor_user_id is null
               and o.actor_redacted
               and o.updated_at >= clock_timestamp() - interval '1 minute'
               and o.actor_redacted = true
               and o.id in (
                   select id from public.agent_operations
                    where actor_redacted = true
                      and payload = jsonb_build_object('redacted', true, 'reason', 'account_deletion')
               );
            get diagnostics v_part = row_count;
            v_affected := v_affected + v_part;
        else
            raise exception 'Resource does not support mutation' using errcode = '22023';
    end case;

    return v_affected;
end;
$function$;


revoke all on function public.inventory_account_deletion_resource(uuid, text) from public, anon, authenticated;
grant execute on function public.inventory_account_deletion_resource(uuid, text) to service_role;
revoke all on function public.mutate_account_deletion_resource(uuid, text, integer, text) from public, anon, authenticated;
grant execute on function public.mutate_account_deletion_resource(uuid, text, integer, text) to service_role;

commit;
