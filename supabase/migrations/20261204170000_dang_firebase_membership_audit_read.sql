-- Phase 243 follow-up: owner/admin access to immutable Firebase membership audit events.
begin;

create or replace function public.list_firebase_membership_events(
    p_actor_firebase_uid text,
    p_organization_id uuid,
    p_limit integer default 50,
    p_offset integer default 0
)
returns table (
    id uuid,
    organization_id uuid,
    actor_firebase_uid text,
    target_firebase_uid text,
    action text,
    previous_status text,
    new_status text,
    previous_role text,
    new_role text,
    assigned_role text,
    invite_id uuid,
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
        raise exception 'Invalid membership audit query' using errcode = '22023';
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
    select e.id, e.organization_id, e.actor_firebase_uid,
           e.target_firebase_uid, e.action, e.previous_status,
           e.new_status, e.previous_role, e.new_role, e.assigned_role,
           e.invite_id, e.created_at
      from public.firebase_membership_events e
     where e.organization_id = p_organization_id
     order by e.created_at desc, e.id desc
     limit p_limit offset p_offset;
end;
$function$;

revoke all on function public.list_firebase_membership_events(text, uuid, integer, integer)
    from public, anon, authenticated, service_role;
grant execute on function public.list_firebase_membership_events(text, uuid, integer, integer)
    to service_role;

comment on function public.list_firebase_membership_events(text, uuid, integer, integer) is
    'Service-only paginated read of immutable Firebase membership audit events for active organization owners/admins.';

commit;
