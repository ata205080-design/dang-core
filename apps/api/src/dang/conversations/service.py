from __future__ import annotations

from typing import Literal, Protocol
from uuid import UUID

from dang.conversations.contracts import ConversationContext
from dang.conversations.redaction import redact_sensitive_text
from dang.conversations.store import SupabaseConversationStore


class ConversationSummarizer(Protocol):
    async def summarize(
        self,
        *,
        previous_summary: str,
        messages: ConversationContext,
        language: str,
        data_classification: Literal[
            "public", "internal", "confidential", "restricted"
        ],
    ) -> str: ...


class ConversationMemoryService:
    """Loads bounded history and performs optimistic, versioned summarization."""

    def __init__(
        self,
        *,
        store: SupabaseConversationStore,
        summarizer: ConversationSummarizer,
        history_limit: int = 40,
        summarize_after_messages: int = 24,
        max_summary_chars: int = 16000,
    ) -> None:
        if not 1 <= history_limit <= 40:
            raise ValueError("Conversation history limit must be between 1 and 40")
        if not 4 <= summarize_after_messages <= 80:
            raise ValueError("Conversation summary threshold must be between 4 and 80")
        if not 500 <= max_summary_chars <= 16000:
            raise ValueError("Conversation summary size must be between 500 and 16000")
        self._store = store
        self._summarizer = summarizer
        self._history_limit = history_limit
        self._summarize_after = summarize_after_messages
        self._max_summary_chars = max_summary_chars

    async def load(
        self,
        *,
        conversation_id: UUID,
        organization_id: UUID,
        access_token: str,
    ) -> ConversationContext:
        return await self._store.load_context(
            conversation_id=conversation_id,
            organization_id=organization_id,
            access_token=access_token,
            limit=self._history_limit,
        )

    async def refresh_summary(
        self,
        *,
        context: ConversationContext,
        language: str,
        data_classification: Literal[
            "public", "internal", "confidential", "restricted"
        ],
        access_token: str,
    ) -> int | None:
        if len(context.messages) < self._summarize_after:
            return None
        latest_message_at = context.messages[-1].created_at
        if (
            context.memory_last_message_at is not None
            and latest_message_at <= context.memory_last_message_at
        ):
            return None

        summary = await self._summarizer.summarize(
            previous_summary=redact_sensitive_text(context.summary),
            messages=context,
            language=language,
            data_classification=data_classification,
        )
        normalized = redact_sensitive_text(summary).strip()
        if not normalized:
            raise ValueError("Conversation summarizer returned an empty summary")
        if len(normalized) > self._max_summary_chars:
            normalized = normalized[: self._max_summary_chars]
        return await self._store.save_summary(
            conversation_id=context.conversation_id,
            organization_id=context.organization_id,
            summary=normalized,
            expected_version=context.version,
            last_message_at=latest_message_at,
            access_token=access_token,
        )
