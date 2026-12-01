from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

import httpx

from dang.conversations.contracts import ConversationContext, ConversationMessage
from dang.integrations.supabase_rest import SupabaseRestClient


class ConversationAccessError(RuntimeError):
    """The conversation does not belong to the authenticated user and tenant."""


class ConversationIdempotencyConflict(RuntimeError):
    """A request ID was reused with a different conversation or message payload."""


class ConversationMemoryConflict(RuntimeError):
    """A concurrent memory update changed the expected version."""


class SupabaseConversationStore:
    """User-token-only persistence for conversation history and versioned memory."""

    def __init__(self, client: SupabaseRestClient) -> None:
        self._client = client

    async def _rpc(self, function_name: str, payload: dict, access_token: str | None):
        try:
            return await self._client.rpc(
                function_name,
                payload,
                access_token=access_token,
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in {403, 404}:
                raise ConversationAccessError(
                    "Conversation is unavailable to the authenticated user"
                ) from exc
            if exc.response.status_code == 409:
                raise ConversationIdempotencyConflict(
                    "Request ID was reused with different conversation data"
                ) from exc
            raise

    async def create_conversation(
        self,
        *,
        organization_id: UUID,
        request_id: UUID,
        title: str,
        access_token: str,
    ) -> UUID:
        result = await self._rpc(
            "create_agent_conversation",
            {
                "p_organization_id": str(organization_id),
                "p_request_id": str(request_id),
                "p_title": title[:160],
            },
            access_token,
        )
        return _uuid_result(result, "conversation")

    async def append_message(
        self,
        *,
        conversation_id: UUID,
        organization_id: UUID,
        request_id: UUID,
        role: Literal["user"],
        content: str,
        access_token: str,
    ) -> UUID:
        result = await self._rpc(
            "append_agent_message",
            {
                "p_conversation_id": str(conversation_id),
                "p_organization_id": str(organization_id),
                "p_request_id": str(request_id),
                "p_role": role,
                "p_content": content,
            },
            access_token,
        )
        return _uuid_result(result, "message")

    async def append_assistant_message(
        self,
        *,
        conversation_id: UUID,
        organization_id: UUID,
        user_id: UUID,
        request_id: UUID,
        content: str,
    ) -> UUID:
        result = await self._rpc(
            "append_agent_assistant_message",
            {
                "p_conversation_id": str(conversation_id),
                "p_organization_id": str(organization_id),
                "p_user_id": str(user_id),
                "p_request_id": str(request_id),
                "p_content": content,
            },
            None,
        )
        return _uuid_result(result, "assistant message")

    async def load_context(
        self,
        *,
        conversation_id: UUID,
        organization_id: UUID,
        access_token: str,
        limit: int = 16,
    ) -> ConversationContext:
        if not 1 <= limit <= 40:
            raise ValueError("Conversation history limit must be between 1 and 40")
        result = await self._rpc(
            "get_agent_conversation_context",
            {
                "p_conversation_id": str(conversation_id),
                "p_organization_id": str(organization_id),
                "p_limit": limit,
            },
            access_token,
        )
        if not isinstance(result, list) or not result:
            raise ConversationAccessError("Conversation is unavailable")
        first = result[0]
        if not isinstance(first, dict):
            raise TypeError("Conversation context RPC returned an invalid row")
        summary = first.get("memory_summary") or ""
        version = first.get("memory_version", 0)
        if not isinstance(summary, str) or not isinstance(version, int):
            raise TypeError("Conversation memory fields are invalid")
        memory_last_message_at = first.get("memory_last_message_at")
        if memory_last_message_at is not None:
            try:
                memory_last_message_at = datetime.fromisoformat(
                    str(memory_last_message_at)
                )
            except ValueError as exc:
                raise ValueError("Conversation memory timestamp is invalid") from exc

        messages = []
        for row in result:
            if not isinstance(row, dict):
                raise TypeError("Conversation context RPC returned an invalid row")
            message_id = row.get("message_id")
            if message_id is None:
                continue
            try:
                created_at = datetime.fromisoformat(str(row["message_created_at"]))
                messages.append(
                    ConversationMessage(
                        message_id=UUID(str(message_id)),
                        role=str(row["message_role"]),
                        content=str(row["message_content"]),
                        created_at=created_at,
                    )
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("Conversation message row is invalid") from exc

        return ConversationContext(
            conversation_id=conversation_id,
            organization_id=organization_id,
            summary=summary,
            version=version,
            messages=tuple(messages),
            memory_last_message_at=memory_last_message_at,
        )

    async def save_summary(
        self,
        *,
        conversation_id: UUID,
        organization_id: UUID,
        summary: str,
        expected_version: int,
        last_message_at: datetime | None,
        access_token: str,
    ) -> int | None:
        if expected_version < 0:
            raise ValueError("Expected memory version cannot be negative")
        result = await self._rpc(
            "save_agent_conversation_memory",
            {
                "p_conversation_id": str(conversation_id),
                "p_organization_id": str(organization_id),
                "p_summary": summary,
                "p_expected_version": expected_version,
                "p_last_message_at": (
                    last_message_at.isoformat() if last_message_at else None
                ),
            },
            access_token,
        )
        if result is None:
            return None
        if isinstance(result, int) and not isinstance(result, bool):
            return result
        if isinstance(result, list) and len(result) == 1:
            value = result[0]
            if isinstance(value, int):
                return value
            if isinstance(value, dict):
                value = next(iter(value.values()), None)
                if isinstance(value, int):
                    return value
        raise ValueError("Conversation memory RPC returned an invalid version")


def _uuid_result(result: object, kind: str) -> UUID:
    if isinstance(result, str):
        try:
            return UUID(result)
        except ValueError as exc:
            raise ValueError(f"Conversation {kind} RPC returned an invalid ID") from exc
    if isinstance(result, list) and len(result) == 1:
        row = result[0]
        if isinstance(row, dict):
            value = next(iter(row.values()), None)
            if isinstance(value, str):
                try:
                    return UUID(value)
                except ValueError as exc:
                    raise ValueError(f"Conversation {kind} RPC returned an invalid ID") from exc
    raise ValueError(f"Conversation {kind} RPC returned an invalid ID")
