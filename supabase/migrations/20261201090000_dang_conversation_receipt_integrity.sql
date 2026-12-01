begin;

-- Bind receipt identity to the actual conversation owner and tenant.
create unique index conversations_receipt_identity_uq
    on public.conversations (id, organization_id, user_id);

create unique index messages_receipt_identity_uq
    on public.messages (conversation_id, id, user_id);

alter table public.agent_conversation_receipts
    add constraint agent_conversation_receipts_conversation_identity_fk
    foreign key (conversation_id, organization_id, user_id)
    references public.conversations (id, organization_id, user_id)
    on delete cascade;

alter table public.agent_message_receipts
    add constraint agent_message_receipts_conversation_identity_fk
    foreign key (conversation_id, organization_id, user_id)
    references public.conversations (id, organization_id, user_id)
    on delete cascade;

alter table public.agent_message_receipts
    add constraint agent_message_receipts_message_identity_fk
    foreign key (conversation_id, message_id, user_id)
    references public.messages (conversation_id, id, user_id)
    on delete cascade;

create index agent_conversation_receipts_conversation_idx
    on public.agent_conversation_receipts (conversation_id, organization_id, user_id);

create index agent_message_receipts_conversation_owner_idx
    on public.agent_message_receipts (conversation_id, organization_id, user_id);

-- Receipt rows must only be written by the validated RPC path.
revoke insert on public.agent_conversation_receipts from authenticated;
revoke insert on public.agent_message_receipts from authenticated;

create or replace function public.create_agent_conversation(
    p_organization_id uuid,
    p_request_id uuid,
    p_title text default null
)
returns uuid
language plpgsql
security definer
set search_path = ''
as $function$
declare
    v_conversation_id uuid;
    v_title text;
    v_title_hash text;
    v_existing_hash text;
begin
    if auth.uid() is null
       or p_organization_id is null
       or p_request_id is null
       or not private.is_org_member(p_organization_id) then
        raise insufficient_privilege using message = 'Active organization membership and request ID are required';
    end if;

    v_title := pg_catalog.left(
        pg_catalog.coalesce(
            pg_catalog.nullif(pg_catalog.btrim(p_title), ''),
            'New conversation'
        ),
        160
    );
    v_title_hash := pg_catalog.md5(v_title);

    perform pg_catalog.pg_advisory_xact_lock(
        pg_catalog.hashtextextended(
            p_organization_id::text || ':' || auth.uid()::text || ':' || p_request_id::text,
            0
        )
    );

    select receipt.conversation_id, receipt.title_hash
      into v_conversation_id, v_existing_hash
      from public.agent_conversation_receipts receipt
     where receipt.organization_id = p_organization_id
       and receipt.user_id = auth.uid()
       and receipt.request_id = p_request_id;

    if v_conversation_id is not null then
        if v_existing_hash <> v_title_hash then
            raise unique_violation using message = 'Request ID was reused with a different conversation title';
        end if;
        return v_conversation_id;
    end if;

    insert into public.conversations (user_id, organization_id, title)
    values (auth.uid(), p_organization_id, v_title)
    returning id into v_conversation_id;

    insert into public.agent_conversation_receipts (
        organization_id, user_id, request_id, conversation_id, title_hash
    )
    values (
        p_organization_id, auth.uid(), p_request_id, v_conversation_id, v_title_hash
    );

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
security definer
set search_path = ''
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
       or pg_catalog.btrim(p_content) = ''
       or pg_catalog.char_length(p_content) > 32000 then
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

    v_content_hash := pg_catalog.md5(p_content);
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
       set updated_at = pg_catalog.now()
     where id = p_conversation_id;

    return v_message_id;
end;
$function$;

revoke all on function public.create_agent_conversation(uuid, uuid, text)
    from public, anon;
revoke all on function public.append_agent_message(uuid, uuid, uuid, text, text)
    from public, anon;

grant execute on function public.create_agent_conversation(uuid, uuid, text)
    to authenticated;
grant execute on function public.append_agent_message(uuid, uuid, uuid, text, text)
    to authenticated;

commit;
