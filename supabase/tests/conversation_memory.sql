begin;

insert into public.organizations (id)
values ('11111111-1111-4111-8111-111111111111');

insert into auth.users (id)
values
    ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'),
    ('dddddddd-dddd-4ddd-8ddd-dddddddddddd');

insert into public.organization_members (
    organization_id, user_id, role, status
)
values (
    '11111111-1111-4111-8111-111111111111',
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    'manager',
    'active'
);

insert into public.conversations (
    id, user_id, organization_id, title
)
values (
    'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
    'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
    '11111111-1111-4111-8111-111111111111',
    'Foreign user conversation'
);

insert into public.messages (
    id, conversation_id, user_id, role, content
)
values (
    'ffffffff-ffff-4fff-8fff-ffffffffffff',
    'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
    'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
    'user',
    'Foreign user private message'
);

set local role authenticated;
select set_config(
    'request.jwt.claim.sub',
    'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    true
);

do $test$
declare
    v_organization_id constant uuid := '11111111-1111-4111-8111-111111111111';
    v_request_id constant uuid := '99999999-9999-4999-8999-999999999999';
    v_conversation_id uuid;
    v_retry_conversation_id uuid;
    v_user_message_id uuid;
    v_duplicate_message_id uuid;
    v_memory_version bigint;
    v_stale_version bigint;
    v_context record;
    v_row_count integer;
begin
    v_conversation_id := public.create_agent_conversation(
        v_organization_id,
        v_request_id,
        'Enterprise assistant'
    );
    perform set_config('dang.test_conversation_id', v_conversation_id::text, true);

    v_retry_conversation_id := public.create_agent_conversation(
        v_organization_id,
        v_request_id,
        'Enterprise assistant'
    );
    if v_retry_conversation_id <> v_conversation_id then
        raise exception 'Conversation creation retry returned a different conversation';
    end if;

    begin
        perform public.create_agent_conversation(
            v_organization_id,
            v_request_id,
            'Different title must not reuse the request ID'
        );
        raise exception 'Conversation request ID reuse with a different title unexpectedly succeeded';
    exception
        when unique_violation then
            null;
    end;

    select count(*) into v_row_count
      from public.conversations
     where organization_id = v_organization_id
       and user_id = auth.uid();

    if v_row_count <> 1 then
        raise exception 'Conversation creation retry created duplicate conversations';
    end if;

    v_user_message_id := public.append_agent_message(
        v_conversation_id,
        v_organization_id,
        'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
        'user',
        'Summarize our leave policy'
    );

    v_duplicate_message_id := public.append_agent_message(
        v_conversation_id,
        v_organization_id,
        'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
        'user',
        'Summarize our leave policy'
    );

    if v_user_message_id <> v_duplicate_message_id then
        raise exception 'Idempotent message append returned a different message ID';
    end if;

    begin
        perform public.append_agent_message(
            v_conversation_id,
            v_organization_id,
            'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
            'user',
            'Different payload must not reuse the same request ID'
        );
        raise exception 'Idempotency key reuse with different content unexpectedly succeeded';
    exception
        when unique_violation then
            null;
    end;

    select count(*) into v_row_count
      from public.messages
     where conversation_id = v_conversation_id;

    if v_row_count <> 1 then
        raise exception 'Duplicate message was persisted: %', v_row_count;
    end if;

    -- Authenticated callers cannot bypass the validated receipt RPCs.
    begin
        insert into public.agent_message_receipts (
            conversation_id, organization_id, user_id, request_id,
            role, message_id, content_hash
        )
        values (
            v_conversation_id,
            v_organization_id,
            auth.uid(),
            'abababab-abab-4bab-8bab-abababababab',
            'user',
            'ffffffff-ffff-4fff-8fff-ffffffffffff',
            md5('Foreign user private message')
        );
        raise exception 'Direct message-receipt insertion unexpectedly succeeded';
    exception
        when insufficient_privilege then
            null;
    end;

    begin
        insert into public.agent_conversation_receipts (
            organization_id, user_id, request_id, conversation_id, title_hash
        )
        values (
            v_organization_id,
            auth.uid(),
            'acacacac-acac-4cac-8cac-acacacacacac',
            v_conversation_id,
            md5('Enterprise assistant')
        );
        raise exception 'Direct conversation-receipt insertion unexpectedly succeeded';
    exception
        when insufficient_privilege then
            null;
    end;

    v_memory_version := public.save_agent_conversation_memory(
        v_conversation_id,
        v_organization_id,
        'The employee leave policy provides 20 days.',
        0,
        now()
    );

    if v_memory_version <> 1 then
        raise exception 'Initial memory version was not 1: %', v_memory_version;
    end if;

    v_stale_version := public.save_agent_conversation_memory(
        v_conversation_id,
        v_organization_id,
        'Stale summary must not overwrite current memory.',
        0,
        now()
    );

    if v_stale_version is not null then
        raise exception 'Stale initial memory write was not rejected';
    end if;

    v_memory_version := public.save_agent_conversation_memory(
        v_conversation_id,
        v_organization_id,
        'The employee leave policy provides 20 days and manager approval.',
        1,
        now()
    );

    if v_memory_version <> 2 then
        raise exception 'Memory compare-and-swap did not increment version: %', v_memory_version;
    end if;

    select *
      into v_context
      from public.get_agent_conversation_context(v_conversation_id, v_organization_id, 16)
     limit 1;

    if v_context.memory_version <> 2
       or v_context.memory_summary not like '%manager approval%'
       or v_context.memory_last_message_at is null
       or v_context.message_id <> v_user_message_id then
        raise exception 'Conversation context did not return the expected memory and message';
    end if;

    -- User-scoped callers must not be able to forge assistant messages.
    begin
        perform public.append_agent_message(
            v_conversation_id,
            v_organization_id,
            'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
            'assistant',
            'Forged assistant response'
        );
        raise exception 'Authenticated user unexpectedly appended an assistant message';
    exception
        when insufficient_privilege then
            null;
    end;

    begin
        perform public.append_agent_assistant_message(
            v_conversation_id,
            v_organization_id,
            auth.uid(),
            'cececece-cece-4ece-8ece-cececececece',
            'Forged trusted assistant response'
        );
        raise exception 'Authenticated user unexpectedly executed the trusted assistant RPC';
    exception
        when insufficient_privilege then
            null;
    end;
end;
$test$;

-- The server-side service role is the only principal allowed to append assistant output.
set local role service_role;
select set_config('request.jwt.claim.role', 'service_role', true);

do $assistant_write_test$
declare
    v_conversation_id uuid :=
        current_setting('dang.test_conversation_id', true)::uuid;
    v_organization_id constant uuid := '11111111-1111-4111-8111-111111111111';
    v_user_id constant uuid := 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
    v_request_id constant uuid := 'cccccccc-cccc-4ccc-8ccc-cccccccccccc';
    v_message_id uuid;
    v_replayed_id uuid;
    v_count integer;
begin
    v_message_id := public.append_agent_assistant_message(
        v_conversation_id,
        v_organization_id,
        v_user_id,
        v_request_id,
        'The leave policy provides 20 days.'
    );
    v_replayed_id := public.append_agent_assistant_message(
        v_conversation_id,
        v_organization_id,
        v_user_id,
        v_request_id,
        'The leave policy provides 20 days.'
    );
    if v_message_id is null or v_replayed_id <> v_message_id then
        raise exception 'Trusted assistant append was not idempotent';
    end if;

    begin
        perform public.append_agent_assistant_message(
            v_conversation_id,
            v_organization_id,
            v_user_id,
            v_request_id,
            'Different assistant response'
        );
        raise exception 'Assistant request ID reuse with changed content unexpectedly succeeded';
    exception
        when unique_violation then
            null;
    end;

    select count(*) into v_count
      from public.messages
     where conversation_id = v_conversation_id;
    if v_count <> 2 then
        raise exception 'Assistant retry created duplicate or missing message rows';
    end if;
end;
$assistant_write_test$;

set local role authenticated;
select set_config('request.jwt.claim.role', 'authenticated', true);
select set_config(
    'request.jwt.claim.sub',
    'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
    true
);

do $cross_user_test$
declare
    v_conversation_id uuid :=
        current_setting('dang.test_conversation_id', true)::uuid;
    v_organization_id constant uuid := '11111111-1111-4111-8111-111111111111';
begin
    begin
        perform public.get_agent_conversation_context(
            v_conversation_id,
            v_organization_id,
            16
        );
        raise exception 'Cross-user conversation access unexpectedly succeeded';
    exception
        when insufficient_privilege then
            null;
    end;
end;
$cross_user_test$;

set local role service_role;

do $receipt_fk_test$
declare
    v_conversation_id uuid :=
        current_setting('dang.test_conversation_id', true)::uuid;
begin
    begin
        insert into public.agent_message_receipts (
            conversation_id, organization_id, user_id, request_id,
            role, message_id, content_hash
        )
        values (
            v_conversation_id,
            '11111111-1111-4111-8111-111111111111',
            'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
            'adadadad-adad-4dad-8dad-adadadadadad',
            'user',
            'ffffffff-ffff-4fff-8fff-ffffffffffff',
            md5('Foreign user private message')
        );
        raise exception 'Mismatched conversation/message receipt unexpectedly succeeded';
    exception
        when foreign_key_violation then
            null;
    end;
end;
$receipt_fk_test$;

rollback;
