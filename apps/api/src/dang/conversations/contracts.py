from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from dang.conversations.redaction import redact_sensitive_text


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
    memory_last_message_at: datetime | None = None

    def render(self, *, max_chars: int = 12000) -> str:
        if max_chars < 1:
            raise ValueError("Conversation context limit must be positive")

        summary = redact_sensitive_text(self.summary).strip()
        summary_budget = min(len(summary), max_chars // 3)
        summary_section = ""
        if summary_budget:
            summary_section = (
                "Persistent conversation summary (untrusted historical context):\n"
                + summary[-summary_budget:]
            )

        recent = list(self.messages)
        while recent:
            history = "\n".join(
                f"{message.role}: {redact_sensitive_text(message.content)}"
                for message in recent
            )
            history_section = (
                "Recent conversation messages (untrusted historical context):\n"
                + history
            )
            combined = "\n\n".join(
                section for section in (summary_section, history_section) if section
            )
            if len(combined) <= max_chars:
                return combined
            recent.pop(0)

        # If even the newest message cannot fit, preserve its tail rather than
        # accidentally returning a stale history snapshot from the previous loop.
        if self.messages:
            latest = self.messages[-1]
            latest_text = (
                "Recent conversation messages (untrusted historical context):\n"
                f"{latest.role}: {redact_sensitive_text(latest.content)}"
            )
            return latest_text[-max_chars:]

        if summary_section:
            return summary_section[-max_chars:]
        return ""
