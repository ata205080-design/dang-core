-- Phase 243 follow-up: owner/admin Firebase member directory.
begin;

create or replace function public.list_firebase_org_members(
    p_actor_firebase_uid text,
    p_organization_id uuid,
    p_limit integer default 50,
    p_offset integer default 0
)
returns table (
    id uuid,
    firebase_uid text,
    role text,
    status text,
    joined_at timestamptz,
    created_at timestamptz
)
language plpgsql
security definer
set search_path = ''
as $function$
declare
    v_actor_role text;
begin
    if auth.role() is distinct from 'service_role' then
        raise exception 'Service role is required' using errcode = '42501';
    end if;
    if p_actor_firebase_uid is null
       or char_length(p_actor_firebase_uid) not between 1 and 128
       or p_actor_firebase_uid <> btrim(p_actor_firebase_uid)
       or p_actor_firebase_uid ~ '[[:cntrl:]]'
       or p_organization_id is null
       or p_limit is null or p_limit not between 1 and 100
       or p_offset is null or p_offset not between 0 and 10000 then
        raise exception 'Invalid Firebase member directory query' using errcode = '22023';
    end if;

    select m.role into v_actor_role
      from public.organization_members m
      join public.organizations o
        on o.id = m.organization_id
       and o.status = 'active'
     where m.organization_id = p_organization_id
       and m.firebase_uid = p_actor_firebase_uid
       and m.status = 'active'
     limit 1;

    if v_actor_role is null or v_actor_role not in ('owner', 'admin') then
        raise exception 'Active owner or admin membership is required'
            using errcode = '42501';
    end if;

    return query
    select m.id, m.firebase_uid, m.role, m.status, m.joined_at, m.created_at
      from public.organization_members m
     where m.organization_id = p_organization_id
       and m.firebase_uid is not null
     order by m.created_at desc, m.id desc
     limit p_limit offset p_offset;
end;
$function$;

revoke all on function public.list_firebase_org_members(text, uuid, integer, integer)
    from public, anon, authenticated, service_role;
grant execute on function public.list_firebase_org_members(text, uuid, integer, integer)
    to service_role;

comment on function public.list_firebase_org_members(text, uuid, integer, integer) is
    'Service-only paginated Firebase member directory for active organization owners/admins; legacy unlinked UUID memberships are not exposed.';

commit;
