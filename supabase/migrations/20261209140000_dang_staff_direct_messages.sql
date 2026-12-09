begin;
create schema if not exists dang_messaging;
revoke all on schema dang_messaging from public, anon, authenticated, service_role;
create table dang_messaging.direct_messages (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references public.organizations(id) on delete cascade,
    sender_id uuid not null references auth.users(id) on delete cascade,
    recipient_id uuid not null references auth.users(id) on delete cascade,
    request_id uuid not null,
    body text not null check (char_length(btrim(body)) between 1 and 4000),
    created_at timestamptz not null default clock_timestamp(),
    check (sender_id <> recipient_id),
    unique (organization_id, sender_id, request_id)
);
alter table dang_messaging.direct_messages enable row level security;
revoke all on dang_messaging.direct_messages from public, anon, authenticated, service_role;
create index dm_sent_time on dang_messaging.direct_messages
    (organization_id, sender_id, created_at desc, id desc);
create index dm_received_time on dang_messaging.direct_messages
    (organization_id, recipient_id, created_at desc, id desc);

create function dang_messaging.send_staff_dm(
    p_org uuid, p_sender uuid, p_recipient uuid, p_request uuid, p_body text
) returns jsonb language plpgsql security definer set search_path = '' as $$
declare
    v_row dang_messaging.direct_messages;
    v_count integer;
begin
    if p_org is null or p_sender is null or p_recipient is null or p_request is null
       or p_sender = p_recipient or p_body is null
       or char_length(btrim(p_body)) not between 1 and 4000 then
        raise exception 'INVALID_MESSAGE' using errcode = '22023';
    end if;
    perform 1 from public.organizations where id = p_org and status = 'active' for share;
    if not found then
        raise exception 'MESSAGE_PARTICIPANTS_UNAVAILABLE' using errcode = '42501';
    end if;
    perform member.user_id from public.organization_members member
      where member.organization_id = p_org and member.user_id in (p_sender, p_recipient)
        and member.status = 'active' and member.role in ('owner', 'admin', 'manager', 'operator')
      order by member.user_id for share;
    get diagnostics v_count = row_count;
    if v_count <> 2 then
        raise exception 'MESSAGE_PARTICIPANTS_UNAVAILABLE' using errcode = '42501';
    end if;
    insert into dang_messaging.direct_messages (organization_id, sender_id, recipient_id, request_id, body)
      values (p_org, p_sender, p_recipient, p_request, btrim(p_body))
      on conflict (organization_id, sender_id, request_id) do nothing returning * into v_row;
    if not found then
        select * into v_row from dang_messaging.direct_messages
          where organization_id = p_org and sender_id = p_sender and request_id = p_request;
        if not found or v_row.recipient_id <> p_recipient or v_row.body <> btrim(p_body) then
            raise exception 'MESSAGE_REQUEST_CONFLICT' using errcode = '23505';
        end if;
    end if;
    return to_jsonb(v_row) - 'request_id';
end;
$$;

create function dang_messaging.list_staff_dm(
    p_org uuid, p_actor uuid, p_peer uuid, p_limit integer, p_before uuid
) returns jsonb language plpgsql stable security definer set search_path = '' as $$
declare
    v_before timestamptz;
    v_page jsonb;
begin
    if p_org is null or p_actor is null or p_actor = p_peer or p_limit is null
       or p_limit not between 1 and 100 then
        raise exception 'INVALID_MESSAGE_PAGE' using errcode = '22023';
    end if;
    if not exists (
        select 1 from public.organization_members m join public.organizations o on o.id = m.organization_id
        where m.organization_id = p_org and m.user_id = p_actor and m.status = 'active'
          and m.role in ('owner', 'admin', 'manager', 'operator') and o.status = 'active'
    ) then
        raise exception 'MESSAGE_PARTICIPANTS_UNAVAILABLE' using errcode = '42501';
    end if;
    if p_before is not null then
        select d.created_at into v_before from dang_messaging.direct_messages d
        where d.id = p_before and d.organization_id = p_org and (
            (d.sender_id = p_actor and (p_peer is null or d.recipient_id = p_peer))
            or (d.recipient_id = p_actor and (p_peer is null or d.sender_id = p_peer))
        );
        if not found then
            raise exception 'INVALID_MESSAGE_CURSOR' using errcode = '22023';
        end if;
    end if;
    select coalesce(jsonb_agg(to_jsonb(page) - 'request_id' order by page.created_at desc, page.id desc), '[]'::jsonb)
    into v_page from (
        select d.* from dang_messaging.direct_messages d where d.organization_id = p_org and (
            (d.sender_id = p_actor and (p_peer is null or d.recipient_id = p_peer))
            or (d.recipient_id = p_actor and (p_peer is null or d.sender_id = p_peer))
        ) and (p_before is null or (d.created_at,d.id) < (v_before,p_before))
        order by d.created_at desc, d.id desc limit p_limit
    ) page;
    return v_page;
end;
$$;

-- Only server-side service_role can cross either boundary. The privileged
-- functions stay in a private schema, and PostgREST sees invoker wrappers only.
grant usage on schema dang_messaging to service_role;
revoke all on function dang_messaging.send_staff_dm(uuid,uuid,uuid,uuid,text) from public, anon, authenticated;
revoke all on function dang_messaging.list_staff_dm(uuid,uuid,uuid,integer,uuid) from public, anon, authenticated;
grant execute on function dang_messaging.send_staff_dm(uuid,uuid,uuid,uuid,text) to service_role;
grant execute on function dang_messaging.list_staff_dm(uuid,uuid,uuid,integer,uuid) to service_role;

create function public.dang_send_staff_dm(
    p_org uuid, p_sender uuid, p_recipient uuid, p_request uuid, p_body text
) returns jsonb language sql security invoker set search_path = '' as $$
    select dang_messaging.send_staff_dm(p_org,p_sender,p_recipient,p_request,p_body);
$$;

create function public.dang_list_staff_dm(
    p_org uuid, p_actor uuid, p_peer uuid, p_limit integer, p_before uuid
) returns jsonb language sql stable security invoker set search_path = '' as $$
    select dang_messaging.list_staff_dm(p_org,p_actor,p_peer,p_limit,p_before);
$$;

revoke all on function public.dang_send_staff_dm(uuid,uuid,uuid,uuid,text) from public, anon, authenticated;
revoke all on function public.dang_list_staff_dm(uuid,uuid,uuid,integer,uuid) from public, anon, authenticated;
grant execute on function public.dang_send_staff_dm(uuid,uuid,uuid,uuid,text) to service_role;
grant execute on function public.dang_list_staff_dm(uuid,uuid,uuid,integer,uuid) to service_role;
commit;
