-- Tenant-scoped, authenticated read API for durable operation status.
-- Source-only migration. Do not apply to canonical Supabase without explicit approval.
begin;

create or replace function public.get_agent_operation_status(
    p_organization_id uuid,
    p_operation_id uuid
) returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
    v_user_id uuid := auth.uid();
    v_role text;
    v_operation public.agent_operations%rowtype;
begin
    if v_user_id is null or p_organization_id is null or p_operation_id is null then
        raise insufficient_privilege using message = 'authenticated organization membership required';
    end if;

    select member.role
      into v_role
      from public.organization_members as member
     where member.organization_id = p_organization_id
       and member.user_id = v_user_id
       and member.status = 'active'
     limit 1;

    if not found then
        raise insufficient_privilege using message = 'active organization membership required';
    end if;

    select operation.*
      into v_operation
      from public.agent_operations as operation
     where operation.organization_id = p_organization_id
       and operation.id = p_operation_id
       and (
           operation.actor_user_id = v_user_id
           or v_role in ('owner', 'admin', 'manager')
       );

    if not found then
        return null;
    end if;

    return jsonb_build_object(
        'operation_id', v_operation.id,
        'request_id', v_operation.request_id,
        'status', v_operation.status,
        'result', v_operation.result,
        'error_code', v_operation.error_code,
        'created_at', v_operation.created_at,
        'updated_at', v_operation.updated_at,
        'completed_at', v_operation.completed_at
    );
end;
$$;

revoke all on function public.get_agent_operation_status(uuid, uuid)
    from public, anon;
grant execute on function public.get_agent_operation_status(uuid, uuid)
    to authenticated;

commit;
