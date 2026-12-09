begin;
alter table dang_messaging.direct_messages add column read_at timestamptz;
create index dm_unread on dang_messaging.direct_messages
    (organization_id, recipient_id) where read_at is null;

create function dang_messaging.active_staff(p_org uuid, p_actor uuid)
returns boolean language sql stable set search_path = '' as $$
    select exists (
        select 1 from public.organization_members m join public.organizations o on o.id = m.organization_id
        where m.organization_id = p_org and m.user_id = p_actor and m.status = 'active'
            and m.role in ('owner', 'admin', 'manager', 'operator') and o.status = 'active'
    );
$$;

create function dang_messaging.acknowledge_staff_dm(p_org uuid, p_actor uuid, p_message uuid)
returns boolean language plpgsql security definer set search_path = '' as $$
begin
    if not dang_messaging.active_staff(p_org,p_actor) then
        raise exception 'MESSAGE_PARTICIPANTS_UNAVAILABLE' using errcode = '42501';
    end if;
    update dang_messaging.direct_messages m
      set read_at = coalesce(m.read_at, clock_timestamp())
      where m.id = p_message and m.organization_id = p_org and m.recipient_id = p_actor;
    return found;
end;
$$;

create function dang_messaging.staff_inbox(p_org uuid, p_actor uuid, p_limit integer, p_after uuid)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
declare
    v_result jsonb;
    v_unread bigint;
begin
    if not dang_messaging.active_staff(p_org,p_actor) then
        raise exception 'MESSAGE_PARTICIPANTS_UNAVAILABLE' using errcode = '42501';
    end if;
    if p_limit is null or p_limit not between 1 and 100 then
        raise exception 'INVALID_CONTACT_LIMIT' using errcode = '22023';
    end if;
    select coalesce(jsonb_agg(to_jsonb(c) order by c.user_id), '[]'::jsonb) into v_result
    from (
        select m.user_id, nullif(left(btrim(p.display_name), 120), '') as display_name
        from public.organization_members m
        left join public.profiles p on p.id = m.user_id
        where m.organization_id = p_org and m.user_id <> p_actor and m.status = 'active'
          and m.role in ('owner', 'admin', 'manager', 'operator')
          and (p_after is null or m.user_id > p_after)
        order by m.user_id limit p_limit
    ) c;
    select count(*) into v_unread from dang_messaging.direct_messages m
      where m.organization_id = p_org and m.recipient_id = p_actor and m.read_at is null;
    return jsonb_build_object('contacts',v_result,'unread_count',v_unread);
end;
$$;

create function public.dang_acknowledge_staff_dm(p_org uuid, p_actor uuid, p_message uuid)
returns boolean language sql set search_path = '' as $$
    select dang_messaging.acknowledge_staff_dm(p_org,p_actor,p_message);
$$;
create function public.dang_staff_dm_inbox(p_org uuid, p_actor uuid, p_limit integer, p_after uuid)
returns jsonb language sql stable set search_path = '' as $$
    select dang_messaging.staff_inbox(p_org,p_actor,p_limit,p_after);
$$;

revoke all on function dang_messaging.active_staff(uuid,uuid) from public, anon, authenticated;
revoke all on function dang_messaging.acknowledge_staff_dm(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function dang_messaging.staff_inbox(uuid,uuid,integer,uuid) from public, anon, authenticated;
revoke all on function public.dang_acknowledge_staff_dm(uuid,uuid,uuid) from public, anon, authenticated;
revoke all on function public.dang_staff_dm_inbox(uuid,uuid,integer,uuid) from public, anon, authenticated;
grant execute on function dang_messaging.acknowledge_staff_dm(uuid,uuid,uuid) to service_role;
grant execute on function dang_messaging.staff_inbox(uuid,uuid,integer,uuid) to service_role;
grant execute on function public.dang_acknowledge_staff_dm(uuid,uuid,uuid) to service_role;
grant execute on function public.dang_staff_dm_inbox(uuid,uuid,integer,uuid) to service_role;
commit;
