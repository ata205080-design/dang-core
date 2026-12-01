begin;

create table public.conversation_memory (
    conversation_id uuid primary key
        references public.conversations(id) on delete cascade,
    organization_id uuid not null
        references public.organizations(id) on delete cascade,
    user_id uuid not null
        references auth.users(id) on delete cascade,
    summary text not null,
    version bigint not null default 1,
    last_message_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    constraint conversation_memory_summary_length
        check (char_length(summary) between 1 and 16000),
    constraint conversation_memory_version_positive
        check (version > 0)
);

create index conversation_memory_tenant_user_idx
    on public.conversation_memory (organization_id, user_id, updated_at desc);

alter table public.conversation_memory enable row level security;

grant select, insert, update on public.conversation_memory to authenticated;
grant select, insert, update on public.conversation_memory to service_role;

create policy conversation_memory_select_scoped
    on public.conversation_memory
    for select to authenticated
    using (
        user_id = (select auth.uid())
        and private.is_org_member(organization_id)
        and exists (
            select 1
              from public.conversations c
             where c.id = conversation_memory.conversation_id
               and c.user_id = (select auth.uid())
               and c.organization_id = conversation_memory.organization_id
        )
    );

create policy conversation_memory_insert_scoped
    on public.conversation_memory
    for insert to authenticated
    with check (
        user_id = (select auth.uid())
        and private.is_org_member(organization_id)
        and exists (
            select 1
              from public.conversations c
             where c.id = conversation_memory.conversation_id
               and c.user_id = (select auth.uid())
               and c.organization_id = conversation_memory.organization_id
        )
    );

create policy conversation_memory_update_scoped
    on public.conversation_memory
    for update to authenticated
    using (
        user_id = (select auth.uid())
        and private.is_org_member(organization_id)
        and exists (
            select 1
              from public.conversations c
             where c.id = conversation_memory.conversation_id
               and c.user_id = (select auth.uid())
               and c.organization_id = conversation_memory.organization_id
        )
    )
    with check (
        user_id = (select auth.uid())
        and private.is_org_member(organization_id)
        and exists (
            select 1
              from public.conversations c
             where c.id = conversation_memory.conversation_id
               and c.user_id = (select auth.uid())
               and c.organization_id = conversation_memory.organization_id
        )
    );

create table public.agent_message_receipts (
    conversation_id uuid not null
        references public.conversations(id) on delete cascade,
    organization_id uuid not null
        references public.organizations(id) on delete cascade,
    user_id uuid not null
        references auth.users(id) on delete cascade,
    request_id uuid not null,
    role text not null check (role in ('user', 'assistant')),
    message_id uuid not null unique
        references public.messages(id) on delete cascade,
    content_hash text not null,
    created_at timestamptz not null default now(),
    primary key (conversation_id, request_id, role)
);

alter table public.agent_message_receipts enable row level security;
grant select, insert on public.agent_message_receipts to authenticated;
grant select, insert on public.agent_message_receipts to service_role;

create policy agent_message_receipts_select_scoped
    on public.agent_message_receipts
    for select to authenticated
    using (
        user_id = (select auth.uid())
        and private.is_org_member(organization_id)
        and exists (
            select 1
              from public.conversations c
             where c.id = agent_message_receipts.conversation_id
               and c.user_id = (select auth.uid())
               and c.organization_id = agent_message_receipts.organization_id
        )
    );

create policy agent_message_receipts_insert_scoped
    on public.agent_message_receipts
    for insert to authenticated
    with check (
        user_id = (select auth.uid())
        and private.is_org_member(organization_id)
        and exists (
            select 1
              from public.conversations c
             where c.id = agent_message_receipts.conversation_id
               and c.user_id = (select auth.uid())
               and c.organization_id = agent_message_receipts.organization_id
        )
    );

create or replace function public.create_agent_conversation(
    p_organization_id uuid,
    p_title text default null
)
returns uuid
language plpgsql
security invoker
set search_path = pg_catalog, public, private, auth
as $function$
declare
    v_conversation_id uuid;
    v_title text;
begin
    if auth.uid() is null
       or p_organization_id is null
       or not private.is_org_member(p_organization_id) then
        raise insufficient_privilege using message = 'Active organization membership is required';
    end if;

    v_title := left(coalesce(nullif(btrim(p_title), ''), 'New conversation'), 160);

    insert into public.conversations (user_id, organization_id, title)
    values (auth.uid(), p_organization_id, v_title)
    returning id into v_conversation_id;

    return v_conversation_id;
end;
$function$;

create or replace function public.append_agent_message(
    p_conversation_id uuid,
    p_organization_id uuid,
    p_request_id uuid,
    p_role text,
    p_content text
)
returns uuid
language plpgsql
security invoker
set search_path = pg_catalog, public, private, auth
as $function$
declare
    v_message_id uuid;
    v_existing_hash text;
    v_content_hash text;
begin
    if auth.uid() is null
       or p_conversation_id is null
       or p_organization_id is null
       or p_request_id is null
       or p_role is null
       or p_role not in ('user', 'assistant')
       or p_content is null
       or btrim(p_content) = ''
       or char_length(p_content) > 32000 then
        raise invalid_parameter_value using message = 'Invalid conversation message';
    end if;

    perform 1
      from public.conversations c
     where c.id = p_conversation_id
       and c.organization_id = p_organization_id
       and c.user_id = auth.uid()
       and private.is_org_member(c.organization_id)
     for update;

    if not found then
        raise insufficient_privilege using message = 'Conversation is not available';
    end if;

    v_content_hash := md5(p_content);
    select receipt.message_id, receipt.content_hash
      into v_message_id, v_existing_hash
      from public.agent_message_receipts receipt
     where receipt.conversation_id = p_conversation_id
       and receipt.request_id = p_request_id
       and receipt.role = p_role;

    if v_message_id is not null then
        if v_existing_hash <> v_content_hash then
            raise unique_violation using message = 'Request ID was reused with different message content';
        end if;
        return v_message_id;
    end if;

    insert into public.messages (conversation_id, user_id, role, content)
    values (p_conversation_id, auth.uid(), p_role, p_content)
    returning id into v_message_id;

    insert into public.agent_message_receipts (
        conversation_id, organization_id, user_id, request_id, role, message_id, content_hash
    )
    values (
        p_conversation_id, p_organization_id, auth.uid(), p_request_id, p_role,
        v_message_id, v_content_hash
    );

    update public.conversations
       set updated_at = now()
     where id = p_conversation_id;

    return v_message_id;
end;
$function$;

create or replace function public.get_agent_conversation_context(
    p_conversation_id uuid,
    p_organization_id uuid,
    p_limit integer default 16
)
returns table (
    memory_summary text,
    memory_version bigint,
    memory_last_message_at timestamptz,
    message_id uuid,
    message_role text,
    message_content text,
    message_created_at timestamptz
)
language plpgsql
stable
security invoker
set search_path = pg_catalog, public, private, auth
as $function$
begin
    if auth.uid() is null
       or not exists (
           select 1
             from public.conversations c
            where c.id = p_conversation_id
              and c.organization_id = p_organization_id
              and c.user_id = auth.uid()
              and private.is_org_member(c.organization_id)
       ) then
        raise insufficient_privilege using message = 'Conversation is not available';
    end if;

    return query
    with conversation_memory_row as (
        select cm.summary, cm.version, cm.last_message_at
          from public.conversation_memory cm
         where cm.conversation_id = p_conversation_id
           and cm.organization_id = p_organization_id
           and cm.user_id = auth.uid()
    ),
    recent_messages as (
        select m.id, m.role, m.content, m.created_at
          from public.messages m
         where m.conversation_id = p_conversation_id
           and m.user_id = auth.uid()
         order by m.created_at desc, m.id desc
         limit greatest(1, least(coalesce(p_limit, 16), 40))
    )
    select
        (select cm.summary from conversation_memory_row cm),
        coalesce((select cm.version from conversation_memory_row cm), 0),
        (select cm.last_message_at from conversation_memory_row cm),
        recent.id,
        recent.role,
        recent.content,
        recent.created_at
      from (select 1) anchor
      left join lateral (
          select rm.id, rm.role, rm.content, rm.created_at
            from recent_messages rm
           order by rm.created_at asc, rm.id asc
      ) recent on true;
end;
$function$;

create or replace function public.save_agent_conversation_memory(
    p_conversation_id uuid,
    p_organization_id uuid,
    p_summary text,
    p_expected_version bigint,
    p_last_message_at timestamptz default null
)
returns bigint
language plpgsql
security invoker
set search_path = pg_catalog, public, private, auth
as $function$
declare
    v_new_version bigint;
begin
    if auth.uid() is null
       or p_expected_version is null
       or p_expected_version < 0
       or p_summary is null
       or btrim(p_summary) = ''
       or char_length(p_summary) > 16000
       or not exists (
           select 1
             from public.conversations c
            where c.id = p_conversation_id
              and c.organization_id = p_organization_id
              and c.user_id = auth.uid()
              and private.is_org_member(c.organization_id)
       ) then
        raise insufficient_privilege using message = 'Conversation memory update is not authorized';
    end if;

    if p_expected_version = 0 then
        insert into public.conversation_memory (
            conversation_id, organization_id, user_id, summary, version, last_message_at
        )
        values (
            p_conversation_id, p_organization_id, auth.uid(), p_summary, 1, p_last_message_at
        )
        on conflict (conversation_id) do nothing
        returning version into v_new_version;
    else
        update public.conversation_memory
           set summary = p_summary,
               version = version + 1,
               last_message_at = p_last_message_at,
               updated_at = now()
         where conversation_id = p_conversation_id
           and organization_id = p_organization_id
           and user_id = auth.uid()
           and version = p_expected_version
        returning version into v_new_version;
    end if;

    return v_new_version;
end;
$function$;

revoke all on function public.create_agent_conversation(uuid, text) from public, anon;
revoke all on function public.append_agent_message(uuid, uuid, uuid, text, text) from public, anon;
revoke all on function public.get_agent_conversation_context(uuid, uuid, integer) from public, anon;
revoke all on function public.save_agent_conversation_memory(uuid, uuid, text, bigint, timestamptz) from public, anon;

grant execute on function public.create_agent_conversation(uuid, text) to authenticated;
grant execute on function public.append_agent_message(uuid, uuid, uuid, text, text) to authenticated;
grant execute on function public.get_agent_conversation_context(uuid, uuid, integer) to authenticated;
grant execute on function public.save_agent_conversation_memory(uuid, uuid, text, bigint, timestamptz) to authenticated;

commit;
