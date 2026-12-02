begin;

-- User-scoped callers may only append user-authored messages.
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
       or p_role is distinct from 'user'
       or p_content is null
       or pg_catalog.btrim(p_content) = ''
       or pg_catalog.char_length(p_content) > 32000 then
        raise insufficient_privilege using message = 'Authenticated users may only append their own user messages';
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
       and receipt.role = 'user';

    if v_message_id is not null then
        if v_existing_hash <> v_content_hash then
            raise unique_violation using message = 'Request ID was reused with different message content';
        end if;
        return v_message_id;
    end if;

    insert into public.messages (conversation_id, user_id, role, content)
    values (p_conversation_id, auth.uid(), 'user', p_content)
    returning id into v_message_id;

    insert into public.agent_message_receipts (
        conversation_id, organization_id, user_id, request_id, role, message_id, content_hash
    )
    values (
        p_conversation_id, p_organization_id, auth.uid(), p_request_id, 'user',
        v_message_id, v_content_hash
    );

    update public.conversations
       set updated_at = pg_catalog.now()
     where id = p_conversation_id;

    return v_message_id;
end;
$function$;

-- Assistant messages are written only by the trusted server-side service role.
create or replace function public.append_agent_assistant_message(
    p_conversation_id uuid,
    p_organization_id uuid,
    p_user_id uuid,
    p_request_id uuid,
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
    if auth.role() is distinct from 'service_role'
       or p_conversation_id is null
       or p_organization_id is null
       or p_user_id is null
       or p_request_id is null
       or p_content is null
       or pg_catalog.btrim(p_content) = ''
       or pg_catalog.char_length(p_content) > 32000 then
        raise insufficient_privilege using message = 'Trusted assistant message write is not permitted';
    end if;

    perform 1
      from public.conversations c
      join public.organization_members m
        on m.organization_id = c.organization_id
       and m.user_id = c.user_id
       and m.status = 'active'
     where c.id = p_conversation_id
       and c.organization_id = p_organization_id
       and c.user_id = p_user_id
     for update of c;

    if not found then
        raise insufficient_privilege using message = 'Conversation owner is not an active organization member';
    end if;

    v_content_hash := pg_catalog.md5(p_content);
    select receipt.message_id, receipt.content_hash
      into v_message_id, v_existing_hash
      from public.agent_message_receipts receipt
     where receipt.conversation_id = p_conversation_id
       and receipt.request_id = p_request_id
       and receipt.role = 'assistant';

    if v_message_id is not null then
        if v_existing_hash <> v_content_hash then
            raise unique_violation using message = 'Assistant request ID was reused with different response content';
        end if;
        return v_message_id;
    end if;

    insert into public.messages (conversation_id, user_id, role, content)
    values (p_conversation_id, p_user_id, 'assistant', p_content)
    returning id into v_message_id;

    insert into public.agent_message_receipts (
        conversation_id, organization_id, user_id, request_id, role, message_id, content_hash
    )
    values (
        p_conversation_id, p_organization_id, p_user_id, p_request_id, 'assistant',
        v_message_id, v_content_hash
    );

    update public.conversations
       set updated_at = pg_catalog.now()
     where id = p_conversation_id;

    return v_message_id;
end;
$function$;

revoke all on function public.append_agent_message(uuid, uuid, uuid, text, text)
    from public, anon;
revoke all on function public.append_agent_assistant_message(uuid, uuid, uuid, uuid, text)
    from public, anon, authenticated;

grant execute on function public.append_agent_message(uuid, uuid, uuid, text, text)
    to authenticated;
grant execute on function public.append_agent_assistant_message(uuid, uuid, uuid, uuid, text)
    to service_role;

commit;
