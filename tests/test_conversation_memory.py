from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest

from dang.conversations.contracts import ConversationContext, ConversationMessage
from dang.conversations.service import ConversationMemoryService
from dang.conversations.store import (
    ConversationAccessError,
    ConversationIdempotencyConflict,
    SupabaseConversationStore,
)


class RpcClientFake:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    async def rpc(self, function_name, payload, *, access_token=None):
        self.calls.append((function_name, payload, access_token))
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def make_context(
    *,
    count=3,
    summary="Previous summary",
    version=2,
    memory_last_message_at=None,
):
    now = datetime.now(UTC)
    messages = tuple(
        ConversationMessage(
            message_id=uuid4(),
            role="user" if index % 2 == 0 else "assistant",
            content=f"Message {index}",
            created_at=now + timedelta(seconds=index),
        )
        for index in range(count)
    )
    return ConversationContext(
        conversation_id=uuid4(),
        organization_id=uuid4(),
        summary=summary,
        version=version,
        messages=messages,
        memory_last_message_at=memory_last_message_at,
    )


@pytest.mark.asyncio
async def test_store_creates_conversation_and_appends_messages_with_user_token():
    conversation_id = uuid4()
    message_id = uuid4()
    client = RpcClientFake([str(conversation_id), str(message_id)])
    store = SupabaseConversationStore(client)
    organization_id = uuid4()
    request_id = uuid4()

    created = await store.create_conversation(
        organization_id=organization_id,
        request_id=request_id,
        title="A" * 200,
        access_token="user-token",
    )
    appended = await store.append_message(
        conversation_id=conversation_id,
        organization_id=organization_id,
        request_id=request_id,
        role="user",
        content="Remember this",
        access_token="user-token",
    )

    assert created == conversation_id
    assert appended == message_id
    assert client.calls[0][0] == "create_agent_conversation"
    assert len(client.calls[0][1]["p_title"]) == 160
    assert client.calls[0][1]["p_request_id"] == str(request_id)
    assert client.calls[0][2] == "user-token"
    assert client.calls[1][0] == "append_agent_message"
    assert client.calls[1][1]["p_request_id"] == str(request_id)
    assert client.calls[1][2] == "user-token"


@pytest.mark.asyncio
async def test_store_appends_assistant_messages_with_service_role_and_verified_owner():
    conversation_id, organization_id, user_id, request_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    message_id = uuid4()
    client = RpcClientFake([str(message_id)])
    store = SupabaseConversationStore(client)

    appended = await store.append_assistant_message(
        conversation_id=conversation_id,
        organization_id=organization_id,
        user_id=user_id,
        request_id=request_id,
        content="Trusted assistant response",
    )

    assert appended == message_id
    assert client.calls[0][0] == "append_agent_assistant_message"
    assert client.calls[0][1] == {
        "p_conversation_id": str(conversation_id),
        "p_organization_id": str(organization_id),
        "p_user_id": str(user_id),
        "p_request_id": str(request_id),
        "p_content": "Trusted assistant response",
    }
    # None selects the server-held service-role bearer in SupabaseRestClient.
    assert client.calls[0][2] is None


@pytest.mark.asyncio
async def test_store_maps_postgrest_idempotency_conflict_to_domain_error():
    request = httpx.Request("POST", "https://project.supabase.co/rest/v1/rpc/append_agent_message")
    response = httpx.Response(409, request=request)
    conflict = httpx.HTTPStatusError(
        "Request ID payload conflict",
        request=request,
        response=response,
    )
    store = SupabaseConversationStore(RpcClientFake([conflict]))
    with pytest.raises(ConversationIdempotencyConflict, match="Request ID"):
        await store.create_conversation(
            organization_id=uuid4(),
            request_id=uuid4(),
            title="New conversation",
            access_token="user-token",
        )


@pytest.mark.asyncio
async def test_store_loads_summary_version_timestamp_and_recent_messages():
    conversation_id, organization_id = uuid4(), uuid4()
    message_id = uuid4()
    created_at = datetime.now(UTC).isoformat()
    client = RpcClientFake([[
        {
            "memory_summary": "Approved policy is 20 days.",
            "memory_version": 4,
            "memory_last_message_at": created_at,
            "message_id": str(message_id),
            "message_role": "assistant",
            "message_content": "The leave policy is 20 days.",
            "message_created_at": created_at,
        },
        {
            "memory_summary": "Approved policy is 20 days.",
            "memory_version": 4,
            "memory_last_message_at": created_at,
            "message_id": None,
            "message_role": None,
            "message_content": None,
            "message_created_at": None,
        },
    ]])
    context = await SupabaseConversationStore(client).load_context(
        conversation_id=conversation_id,
        organization_id=organization_id,
        access_token="user-token",
        limit=12,
    )
    assert context.conversation_id == conversation_id
    assert context.organization_id == organization_id
    assert context.version == 4
    assert context.summary == "Approved policy is 20 days."
    assert context.memory_last_message_at == datetime.fromisoformat(created_at)
    assert len(context.messages) == 1
    assert context.messages[0].message_id == message_id
    assert client.calls[0][1]["p_limit"] == 12


@pytest.mark.asyncio
async def test_store_uses_compare_and_swap_for_summary_updates():
    client = RpcClientFake([5, None])
    store = SupabaseConversationStore(client)
    context = make_context()

    version = await store.save_summary(
        conversation_id=context.conversation_id,
        organization_id=context.organization_id,
        summary="Updated summary",
        expected_version=4,
        last_message_at=context.messages[-1].created_at,
        access_token="user-token",
    )
    stale = await store.save_summary(
        conversation_id=context.conversation_id,
        organization_id=context.organization_id,
        summary="Stale summary",
        expected_version=4,
        last_message_at=None,
        access_token="user-token",
    )
    assert version == 5
    assert stale is None
    assert client.calls[0][1]["p_expected_version"] == 4
    assert client.calls[1][1]["p_expected_version"] == 4


@pytest.mark.asyncio
async def test_store_rejects_empty_or_invalid_rpc_context():
    store = SupabaseConversationStore(RpcClientFake([[], [{"memory_version": "bad"}]]))
    with pytest.raises(ConversationAccessError, match="unavailable"):
        await store.load_context(
            conversation_id=uuid4(),
            organization_id=uuid4(),
            access_token="token",
        )

    with pytest.raises(TypeError, match="memory fields"):
        await store.load_context(
            conversation_id=uuid4(),
            organization_id=uuid4(),
            access_token="token",
        )


class StoreFake:
    def __init__(self, saved_version=5):
        self.saved_version = saved_version
        self.calls = []

    async def load_context(self, **kwargs):
        self.calls.append(("load", kwargs))
        return make_context()

    async def save_summary(self, **kwargs):
        self.calls.append(("save", kwargs))
        return self.saved_version


class SummarizerFake:
    def __init__(self, output="Compact summary"):
        self.output = output
        self.calls = []

    async def summarize(self, **kwargs):
        self.calls.append(kwargs)
        return self.output


@pytest.mark.asyncio
async def test_memory_service_summarizes_after_threshold_and_saves_expected_version():
    context = make_context(count=24, version=4)
    store = StoreFake(saved_version=5)
    summarizer = SummarizerFake()
    service = ConversationMemoryService(
        store=store,
        summarizer=summarizer,
        history_limit=32,
        summarize_after_messages=24,
    )
    version = await service.refresh_summary(
        context=context,
        language="fa",
        data_classification="internal",
        access_token="user-token",
    )
    assert version == 5
    assert summarizer.calls[0]["previous_summary"] == "Previous summary"
    assert summarizer.calls[0]["messages"] == context
    assert store.calls[0][1]["expected_version"] == 4
    assert store.calls[0][1]["access_token"] == "user-token"


@pytest.mark.asyncio
async def test_memory_service_skips_summary_when_no_new_messages_are_uncovered():
    context = make_context(count=24)
    context = ConversationContext(
        conversation_id=context.conversation_id,
        organization_id=context.organization_id,
        summary=context.summary,
        version=context.version,
        messages=context.messages,
        memory_last_message_at=context.messages[-1].created_at,
    )
    store = StoreFake()
    summarizer = SummarizerFake()
    service = ConversationMemoryService(
        store=store,
        summarizer=summarizer,
        summarize_after_messages=24,
    )
    result = await service.refresh_summary(
        context=context,
        language="en",
        data_classification="internal",
        access_token="user-token",
    )
    assert result is None
    assert summarizer.calls == []
    assert store.calls == []


@pytest.mark.asyncio
async def test_memory_service_skips_short_history_and_redacts_summarizer_output():
    context = make_context(count=8)
    store = StoreFake(saved_version=5)
    summarizer = SummarizerFake(output="API_KEY=sk-123456789012345678901234")
    service = ConversationMemoryService(
        store=store,
        summarizer=summarizer,
        summarize_after_messages=24,
    )
    result = await service.refresh_summary(
        context=context,
        language="en",
        data_classification="internal",
        access_token="user-token",
    )
    assert result is None
    assert summarizer.calls == []
    assert store.calls == []

    long_context = make_context(count=24)
    result = await service.refresh_summary(
        context=long_context,
        language="en",
        data_classification="internal",
        access_token="user-token",
    )
    assert result == 5
    assert "123456789012345678901234" not in store.calls[0][1]["summary"]


def test_conversation_context_redacts_credentials_and_keeps_recent_history():
    context = make_context(count=2, summary="access_token=very-secret-value")
    context = ConversationContext(
        conversation_id=context.conversation_id,
        organization_id=context.organization_id,
        summary=context.summary,
        version=context.version,
        messages=(
            ConversationMessage(
                message_id=uuid4(),
                role="user",
                content="Use Bearer abcdefghijklmnopqrstuvwxyz. API_KEY=sk-12345678901234567890",
                created_at=datetime.now(UTC),
            ),
        ),
    )
    rendered = context.render(max_chars=5000)
    assert "very-secret-value" not in rendered
    assert "abcdefghijklmnopqrstuvwxyz" not in rendered
    assert "sk-12345678901234567890" not in rendered
    assert "untrusted historical context" in rendered


def test_conversation_context_renders_memory_and_history_as_distinct_untrusted_sections():
    context = make_context(count=2)
    rendered = context.render(max_chars=5000)
    assert "Persistent conversation summary (untrusted historical context)" in rendered
    assert "Recent conversation messages (untrusted historical context)" in rendered
    assert "user: Message 0" in rendered
