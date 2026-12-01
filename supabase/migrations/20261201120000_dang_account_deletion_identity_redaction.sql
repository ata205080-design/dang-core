-- Phase 210: resolve restrictive user references before Auth deletion.
-- Preserve approval/operation history while removing direct auth.users references.
begin;

alter table public.approval_requests
    alter column requester_id drop not null,
    add column requester_redacted boolean not null default false,
    add column approver_redacted boolean not null default false,
    drop constraint approval_requests_requester_id_fkey,
    drop constraint approval_requests_approver_id_fkey,
    drop constraint approval_requests_approver_distinct,
    drop constraint approval_requests_decision_consistency,
    add constraint approval_requests_requester_redaction
        check ((requester_id is null) = requester_redacted),
    add constraint approval_requests_approver_redaction
        check (not approver_redacted or approver_id is null),
    add constraint approval_requests_approver_distinct
        check (approver_id is null or requester_id is null or approver_id <> requester_id),
    add constraint approval_requests_decision_consistency
        check (
            (
                status = 'pending'
                and requester_id is not null
                and not requester_redacted
                and approver_id is null
                and not approver_redacted
                and decided_at is null
            )
            or (
                status in ('approved', 'rejected')
                and (requester_id is not null or requester_redacted)
                and (approver_id is not null or approver_redacted)
                and decided_at is not null
            )
            or (
                status in ('expired', 'cancelled')
                and (requester_id is not null or requester_redacted)
            )
        );

alter table public.approval_requests
    add constraint approval_requests_requester_id_fkey
        foreign key (requester_id) references auth.users(id) on delete set null,
    add constraint approval_requests_approver_id_fkey
        foreign key (approver_id) references auth.users(id) on delete set null;

alter table public.agent_operations
    alter column actor_user_id drop not null,
    add column actor_redacted boolean not null default false,
    drop constraint agent_operations_actor_user_id_fkey,
    add constraint agent_operations_actor_user_id_fkey
        foreign key (actor_user_id) references auth.users(id) on delete set null,
    add constraint agent_operations_actor_redaction
        check ((actor_user_id is null) = actor_redacted);

create or replace function public._mark_account_deletion_approval_identity()
returns trigger
language plpgsql
set search_path = pg_catalog
as $function$
begin
    if old.requester_id is not null and new.requester_id is null then
        new.requester_redacted := true;
        if new.status = 'pending' then
            new.status := 'cancelled';
            new.decided_at := coalesce(new.decided_at, clock_timestamp());
            new.decision_reason := 'requester_account_deleted';
        end if;
    end if;
    if old.approver_id is not null and new.approver_id is null then
        new.approver_redacted := true;
    end if;
    return new;
end;
$function$;

create trigger approval_requests_account_deletion_redaction
before update of requester_id, approver_id on public.approval_requests
for each row execute function public._mark_account_deletion_approval_identity();

create or replace function public._mark_account_deletion_operation_identity()
returns trigger
language plpgsql
set search_path = pg_catalog
as $function$
begin
    if old.actor_user_id is not null and new.actor_user_id is null then
        new.actor_redacted := true;
    end if;
    return new;
end;
$function$;

create trigger agent_operations_account_deletion_redaction
before update of actor_user_id on public.agent_operations
for each row execute function public._mark_account_deletion_operation_identity();

create or replace function public.inspect_account_deletion_preconditions(p_user_id uuid)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public, auth, storage
as $function$
declare
    v_creator_count integer;
    v_last_owner_count integer;
    v_org_conversation_count integer;
    v_storage_count integer;
    v_unknown_storage_count integer;
    v_active_run_step_count integer;
    v_active_operation_count integer;
    v_blockers jsonb := '[]'::jsonb;
begin
    if auth.role() <> 'service_role' then
        raise exception 'Service role is required' using errcode = '42501';
    end if;
    if p_user_id is null then
        raise exception 'User ID is required' using errcode = '22004';
    end if;

    select count(*)::integer into v_creator_count
      from public.organizations where created_by = p_user_id;

    select count(*)::integer into v_last_owner_count
      from public.organization_members m
     where m.user_id = p_user_id and m.role = 'owner'
       and not exists (
            select 1 from public.organization_members successor
             where successor.organization_id = m.organization_id
               and successor.user_id <> p_user_id
               and successor.role = 'owner'
               and successor.status = 'active'
       );

    select count(*)::integer into v_org_conversation_count
      from public.conversations
     where user_id = p_user_id and organization_id is not null;

    select count(*)::integer into v_active_run_step_count
      from public.agent_run_steps s
      join public.agent_runs r
        on r.id = s.run_id and r.organization_id = s.organization_id
     where r.user_id = p_user_id
       and s.status in ('pending', 'running', 'awaiting_approval');

    select count(*)::integer into v_active_operation_count
      from public.agent_operations o
     where o.actor_user_id = p_user_id
       and (
            o.status in ('accepted', 'running', 'retryable_failure')
            or exists (
                select 1 from public.agent_outbox b
                 where b.operation_id = o.id
                   and b.status in ('pending', 'processing', 'dead_letter')
            )
       );

    if to_regclass('storage.objects') is null
       or not exists (
            select 1 from information_schema.columns
             where table_schema = 'storage' and table_name = 'objects'
               and column_name in ('owner', 'owner_id')
       ) then
        v_storage_count := 1;
        v_blockers := v_blockers || jsonb_build_array(
            jsonb_build_object('code', 'STORAGE_OWNERSHIP_INVENTORY_UNAVAILABLE', 'count', 1)
        );
    else
        select count(*)::integer into v_storage_count
          from storage.objects o
         where coalesce(to_jsonb(o)->>'owner', '') = p_user_id::text
            or coalesce(to_jsonb(o)->>'owner_id', '') = p_user_id::text;
        select count(*)::integer into v_unknown_storage_count
          from storage.objects o
         where coalesce(to_jsonb(o)->>'owner', '') = ''
           and coalesce(to_jsonb(o)->>'owner_id', '') = '';
        if v_storage_count > 0 then
            v_blockers := v_blockers || jsonb_build_array(
                jsonb_build_object('code', 'USER_STORAGE_OBJECT_HANDOFF_REQUIRED', 'count', v_storage_count)
            );
        end if;
        if v_unknown_storage_count > 0 then
            v_blockers := v_blockers || jsonb_build_array(
                jsonb_build_object('code', 'STORAGE_OBJECT_OWNERSHIP_UNVERIFIED', 'count', v_unknown_storage_count)
            );
        end if;
    end if;

    if v_creator_count > 0 then
        v_blockers := v_blockers || jsonb_build_array(
            jsonb_build_object('code', 'ORGANIZATION_CREATOR_TRANSFER_REQUIRED', 'count', v_creator_count)
        );
    end if;
    if v_last_owner_count > 0 then
        v_blockers := v_blockers || jsonb_build_array(
            jsonb_build_object('code', 'ORGANIZATION_LAST_OWNER_TRANSFER_REQUIRED', 'count', v_last_owner_count)
        );
    end if;
    if v_org_conversation_count > 0 then
        v_blockers := v_blockers || jsonb_build_array(
            jsonb_build_object('code', 'ORGANIZATION_CONVERSATION_HANDOFF_REQUIRED', 'count', v_org_conversation_count)
        );
    end if;
    if v_active_run_step_count > 0 then
        v_blockers := v_blockers || jsonb_build_array(
            jsonb_build_object('code', 'ACTIVE_AGENT_RUN_STEPS_MUST_SETTLE', 'count', v_active_run_step_count)
        );
    end if;
    if v_active_operation_count > 0 then
        v_blockers := v_blockers || jsonb_build_array(
            jsonb_build_object('code', 'ACTIVE_AGENT_OPERATIONS_MUST_SETTLE', 'count', v_active_operation_count)
        );
    end if;

    return jsonb_build_object(
        'can_finalize', jsonb_array_length(v_blockers) = 0,
        'blockers', v_blockers
    );
end;
$function$;

revoke all on function public.inspect_account_deletion_preconditions(uuid) from public, anon, authenticated;
grant execute on function public.inspect_account_deletion_preconditions(uuid) to service_role;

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
        'tenant_creator_attribution', 'approval_operation_identity'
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
        when 'approval_operation_identity' then
            select count(*)::integer into v_count
              from public.approval_requests
             where requester_id = p_user_id or approver_id = p_user_id;
            select v_count + count(*)::integer into v_count
              from public.agent_operations where actor_user_id = p_user_id;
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
        when 'approval_operation_identity' then
            update public.approval_requests
               set requester_id = case when requester_id = p_user_id then null else requester_id end,
                   approver_id = case when approver_id = p_user_id then null else approver_id end,
                   updated_at = clock_timestamp()
             where requester_id = p_user_id or approver_id = p_user_id;
            get diagnostics v_affected = row_count;
            update public.agent_operations
               set actor_user_id = null,
                   updated_at = clock_timestamp()
             where actor_user_id = p_user_id;
            get diagnostics v_part = row_count;
            v_affected := v_affected + v_part;
        else
            raise exception 'Resource does not support mutation' using errcode = '22023';
    end case;

    return v_affected;
end;
$function$;


revoke all on function public._mark_account_deletion_approval_identity() from public, anon, authenticated;
revoke all on function public._mark_account_deletion_operation_identity() from public, anon, authenticated;

commit;
