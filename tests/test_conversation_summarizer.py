from __future__ import annotations

import json
from uuid import uuid4

import pytest

from dang.conversations.contracts import ConversationContext
from dang.conversations.summarizer import LLMConversationSummarizer
from dang.providers.contracts import GenerationResponse
from dang.providers.routing import ModelRoutingPolicy


class RouterFake:
    def __init__(self) -> None:
        self.requests = []

    async def generate(self, *, request, policy):
        self.requests.append((request, policy))
        return GenerationResponse(
            content="Updated compact summary",
            provider_id="test",
            model_id="test-model",
        )


def _context() -> ConversationContext:
    return ConversationContext(
        conversation_id=uuid4(),
        organization_id=uuid4(),
        summary="",
        version=1,
        messages=(),
    )


@pytest.mark.asyncio
async def test_summarizer_enforces_hard_input_limit_for_oversized_previous_summary():
    router = RouterFake()
    summarizer = LLMConversationSummarizer(
        model_router=router,
        routing_policy=ModelRoutingPolicy(),
        max_input_chars=1000,
    )

    result = await summarizer.summarize(
        previous_summary="Verified historical fact. " * 10000,
        messages=_context(),
        language="en",
        data_classification="internal",
    )

    serialized = router.requests[0][0].messages[1].content
    assert len(serialized) <= 1000
    evidence = json.loads(serialized)
    assert evidence["recent_messages"] == []
    assert evidence["previous_summary"]
    assert result == "Updated compact summary"
