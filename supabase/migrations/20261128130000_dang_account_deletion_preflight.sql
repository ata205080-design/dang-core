begin;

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
    v_blockers jsonb := '[]'::jsonb;
begin
    if auth.role() <> 'service_role' then
        raise exception 'Service role is required' using errcode = '42501';
    end if;
    if p_user_id is null then
        raise exception 'User ID is required' using errcode = '22004';
    end if;

    select count(*)::integer into v_creator_count
      from public.organizations
     where created_by = p_user_id;

    select count(*)::integer into v_last_owner_count
      from public.organization_members m
     where m.user_id = p_user_id
       and m.role = 'owner'
       and not exists (
            select 1
              from public.organization_members successor
             where successor.organization_id = m.organization_id
               and successor.user_id <> p_user_id
               and successor.role = 'owner'
               and successor.status = 'active'
       );

    select count(*)::integer into v_org_conversation_count
      from public.conversations
     where user_id = p_user_id
       and organization_id is not null;

    if to_regclass('storage.objects') is null
       or not exists (
            select 1 from information_schema.columns
             where table_schema = 'storage'
               and table_name = 'objects'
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

    return jsonb_build_object(
        'can_finalize', jsonb_array_length(v_blockers) = 0,
        'blockers', v_blockers
    );
end;
$function$;

revoke all on function public.inspect_account_deletion_preconditions(uuid) from public, anon, authenticated;
grant execute on function public.inspect_account_deletion_preconditions(uuid) to service_role;

commit;
