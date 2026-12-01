-- Authenticated, tenant-scoped inbox for pending approval requests.
-- Identity and organization roles are derived from the verified Supabase JWT.

begin;

create or replace function public.list_pending_approval_requests(
    p_limit integer default 25,
    p_offset integer default 0
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_actor_id uuid := auth.uid();
    v_limit integer := least(greatest(coalesce(p_limit, 25), 1), 100);
    v_offset integer := greatest(coalesce(p_offset, 0), 0);
    v_items jsonb;
    v_total bigint;
begin
    if v_actor_id is null then
        raise exception 'Authentication required' using errcode = '28000';
    end if;

    select count(*)
      into v_total
      from public.approval_requests a
     where a.status = 'pending'
       and a.requester_id <> v_actor_id
       and a.expires_at > now()
       and private.has_org_role(
           a.organization_id,
           array['owner', 'admin', 'manager']::text[]
       );

    select coalesce(
        jsonb_agg(
            jsonb_build_object(
                'approval_id', page.id,
                'organization_id', page.organization_id,
                'request_id', page.request_id,
                'requester_id', page.requester_id,
                'tool_key', page.tool_key,
                'tool_version', page.tool_version,
                'status', page.status,
                'expires_at', page.expires_at,
                'created_at', page.created_at
            )
            order by page.created_at asc
        ),
        '[]'::jsonb
    )
      into v_items
      from (
          select
              a.id,
              a.organization_id,
              a.request_id,
              a.requester_id,
              a.tool_key,
              a.tool_version,
              a.status,
              a.expires_at,
              a.created_at
            from public.approval_requests a
           where a.status = 'pending'
             and a.requester_id <> v_actor_id
             and a.expires_at > now()
             and private.has_org_role(
                 a.organization_id,
                 array['owner', 'admin', 'manager']::text[]
             )
           order by a.created_at asc
           limit v_limit
          offset v_offset
      ) page;

    return jsonb_build_object(
        'items', v_items,
        'total', v_total,
        'limit', v_limit,
        'offset', v_offset
    );
end;
$$;

revoke all on function public.list_pending_approval_requests(integer, integer)
    from public, anon, service_role;
grant execute on function public.list_pending_approval_requests(integer, integer)
    to authenticated;

commit;
