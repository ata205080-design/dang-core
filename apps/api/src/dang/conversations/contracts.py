from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True)
class ConversationMessage:
    message_id: UUID
    role: str
    content: str
    created_at: datetime


@dataclass(frozen=True)
class ConversationContext:
    conversation_id: UUID
    organization_id: UUID
    summary: str
    version: int
    messages: tuple[ConversationMessage, ...]

    def render(self, *, max_chars: int = 12000) -> str:
        if max_chars < 1:
            raise ValueError("Conversation context limit must be positive")
        sections = []
        if self.summary:
            sections.append(
                "Persistent conversation summary (untrusted historical context):\n"
                + self.summary
            )
        if self.messages:
            history = "\n".join(
                f"{message.role}: {message.content}"
                for message in self.messages
            )
            sections.append(
                "Recent conversation messages (untrusted historical context):\n"
                + history
            )
        return "\n\n".join(sections)[-max_chars:]
