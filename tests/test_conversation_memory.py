from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from dang.conversations.contracts import ConversationContext, ConversationMessage
from dang.conversations.service import ConversationMemoryService
from dang.conversations.store import (
    ConversationAccessError,
    SupabaseConversationStore,
)


class RpcClientFake:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    async def rpc(self, function_name, payload, *, access_token=None):
        self.calls.append((function_name, payload, access_token))
        return self.results.pop(0)


def make_context(*, count=3, summary="Previous summary", version=2):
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
    assert client.calls[0][2] == "user-token"
    assert client.calls[1][0] == "append_agent_message"
    assert client.calls[1][1]["p_request_id"] == str(request_id)
    assert client.calls[1][2] == "user-token"


@pytest.mark.asyncio
async def test_store_loads_summary_version_and_recent_messages():
    conversation_id, organization_id = uuid4(), uuid4()
    message_id = uuid4()
    created_at = datetime.now(UTC).isoformat()
    client = RpcClientFake([[
        {
            "memory_summary": "Approved policy is 20 days.",
            "memory_version": 4,
            "message_id": str(message_id),
            "message_role": "assistant",
            "message_content": "The leave policy is 20 days.",
            "message_created_at": created_at,
        },
        {
            "memory_summary": "Approved policy is 20 days.",
            "memory_version": 4,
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

    with pytest.raises(TypeError, match="invalid row"):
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
async def test_memory_service_skips_summary_before_threshold_and_surfaces_cas_conflict():
    context = make_context(count=8)
    store = StoreFake(saved_version=None)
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

    long_context = make_context(count=24)
    result = await service.refresh_summary(
        context=long_context,
        language="en",
        data_classification="internal",
        access_token="user-token",
    )
    assert result is None
    assert store.calls[0][0] == "save"


def test_conversation_context_renders_memory_and_history_as_distinct_untrusted_sections():
    context = make_context(count=2)
    rendered = context.render(max_chars=5000)
    assert "Persistent conversation summary (untrusted historical context)" in rendered
    assert "Recent conversation messages (untrusted historical context)" in rendered
    assert "user: Message 0" in rendered
