from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

logger = logging.getLogger(__name__)


class HarnessEventType(StrEnum):
    RUN_STARTED = "run_started"
    PLAN_READY = "plan_ready"
    TOOL_STARTED = "tool_started"
    TOOL_FINISHED = "tool_finished"
    RUN_FINISHED = "run_finished"
    RUN_PAUSED = "run_paused"
    RUN_FAILED = "run_failed"


class HarnessEvent(BaseModel):
    """Metadata-only event. Prompts, arguments, credentials and tool results are excluded."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    event_type: HarnessEventType
    run_id: UUID
    organization_id: UUID
    actor_id: UUID
    trace_id: UUID
    state: str = Field(min_length=1, max_length=40)
    version: int = Field(ge=0)
    step_id: str | None = Field(default=None, max_length=32)
    status: str | None = Field(default=None, max_length=40)
    error_code: str | None = Field(default=None, max_length=128)
    duration_ms: int | None = Field(default=None, ge=0)
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("occurred_at")
    @classmethod
    def validate_timestamp(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Harness event timestamp must be timezone-aware")
        return value


class HarnessEventSink(Protocol):
    def emit(self, event: HarnessEvent) -> None: ...


class NullHarnessEventSink:
    def emit(self, event: HarnessEvent) -> None:
        return None


class LoggingHarnessEventSink:
    """Structured metadata logging; event payloads never contain user content."""

    def emit(self, event: HarnessEvent) -> None:
        logger.info("dang.harness.event", extra={"harness_event": event.model_dump(mode="json")})


def emit_harness_event(sink: HarnessEventSink, event: HarnessEvent) -> None:
    """Observability must never break the agent execution path."""
    try:
        sink.emit(event)
    except Exception:  # noqa: BLE001
        logger.exception("Harness observer failed; execution continues")


@dataclass(frozen=True)
class BoundedContext:
    knowledge: str
    conversation: str
    knowledge_truncated: bool
    conversation_truncated: bool
    total_chars: int


class HarnessContextManager:
    """Deterministic character-budget manager; keeps knowledge first and recent history last."""

    def __init__(
        self,
        *,
        max_knowledge_chars: int = 16_000,
        max_conversation_chars: int = 16_000,
        max_total_chars: int = 32_000,
    ) -> None:
        if min(max_knowledge_chars, max_conversation_chars, max_total_chars) < 1:
            raise ValueError("Harness context limits must be positive")
        if max_total_chars < max_knowledge_chars:
            raise ValueError("Total context limit cannot be smaller than knowledge limit")
        self.max_knowledge_chars = max_knowledge_chars
        self.max_conversation_chars = max_conversation_chars
        self.max_total_chars = max_total_chars

    @staticmethod
    def _recent_tail(value: str, limit: int) -> str:
        if len(value) <= limit:
            return value
        start = len(value) - limit
        boundary = value.find("\n", start)
        if boundary >= 0 and boundary + 1 < len(value):
            start = boundary + 1
        return value[start:]

    def bound(self, *, knowledge: str, conversation: str) -> BoundedContext:
        knowledge = knowledge.strip()
        conversation = conversation.strip()
        bounded_knowledge = knowledge[: self.max_knowledge_chars]
        remaining = max(0, self.max_total_chars - len(bounded_knowledge))
        conversation_limit = min(self.max_conversation_chars, remaining)
        bounded_conversation = self._recent_tail(conversation, conversation_limit)
        return BoundedContext(
            knowledge=bounded_knowledge,
            conversation=bounded_conversation,
            knowledge_truncated=len(bounded_knowledge) < len(knowledge),
            conversation_truncated=len(bounded_conversation) < len(conversation),
            total_chars=len(bounded_knowledge) + len(bounded_conversation),
        )


class HarnessErrorKind(StrEnum):
    VALIDATION = "validation"
    POLICY = "policy"
    TRANSIENT = "transient"
    UNKNOWN_OUTCOME = "unknown_outcome"
    INTERNAL = "internal"


@dataclass(frozen=True)
class HarnessErrorClassification:
    kind: HarnessErrorKind
    code: str
    retryable: bool


def classify_harness_error(
    error: BaseException,
    *,
    side_effect_started: bool = False,
) -> HarnessErrorClassification:
    """Classify errors without retrying ambiguous external side effects."""
    if isinstance(error, (asyncio.CancelledError, KeyboardInterrupt, SystemExit)):
        raise error
    if isinstance(error, TimeoutError):
        if side_effect_started:
            return HarnessErrorClassification(
                HarnessErrorKind.UNKNOWN_OUTCOME,
                "HARNESS_EXTERNAL_OUTCOME_UNKNOWN",
                False,
            )
        return HarnessErrorClassification(
            HarnessErrorKind.TRANSIENT,
            "HARNESS_PRE_EXECUTION_TIMEOUT",
            True,
        )
    if isinstance(error, PermissionError):
        return HarnessErrorClassification(
            HarnessErrorKind.POLICY, "HARNESS_POLICY_DENIED", False
        )
    if isinstance(error, (ValueError, TypeError)):
        return HarnessErrorClassification(
            HarnessErrorKind.VALIDATION, "HARNESS_INPUT_INVALID", False
        )
    return HarnessErrorClassification(
        HarnessErrorKind.INTERNAL, "HARNESS_INTERNAL_ERROR", False
    )


class SandboxViolation(ValueError):
    """A tool request or result violated the bounded execution boundary."""


@dataclass(frozen=True)
class ToolSandboxLimits:
    max_request_bytes: int = 1_048_576
    max_response_bytes: int = 1_048_576
    allowed_providers: frozenset[str] = frozenset({"local", "api", "mcp", "n8n"})

    def __post_init__(self) -> None:
        if not 1024 <= self.max_request_bytes <= 8_388_608:
            raise ValueError("Sandbox request limit must be between 1 KiB and 8 MiB")
        if not 1024 <= self.max_response_bytes <= 8_388_608:
            raise ValueError("Sandbox response limit must be between 1 KiB and 8 MiB")
        if not self.allowed_providers or not self.allowed_providers.issubset(
            {"local", "api", "mcp", "n8n"}
        ):
            raise ValueError("Sandbox provider allowlist is invalid")


class ToolExecutionSandbox:
    """Logical tool boundary, not an OS/container sandbox or arbitrary-code runner.

    Network isolation remains the responsibility of the existing egress proxy and
    deployment network policy. This boundary validates trusted dispatch envelopes
    and caps serialized request/response sizes before data crosses adapters.
    """

    _TOOL_ID = re.compile(r"^[a-z][a-z0-9_.-]{2,127}$")

    def __init__(self, limits: ToolSandboxLimits | None = None) -> None:
        self.limits = limits or ToolSandboxLimits()

    @staticmethod
    def _encoded_size(value: Any) -> int:
        try:
            return len(
                json.dumps(
                    value,
                    ensure_ascii=False,
                    allow_nan=False,
                    separators=(",", ":"),
                ).encode("utf-8")
            )
        except (TypeError, ValueError) as exc:
            raise SandboxViolation("SANDBOX_NON_JSON_PAYLOAD") from exc

    def validate_request(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            raise SandboxViolation("SANDBOX_REQUEST_INVALID")
        tool = payload.get("tool")
        actor = payload.get("actor")
        execution = payload.get("execution")
        if not isinstance(tool, dict) or not isinstance(actor, dict):
            raise SandboxViolation("SANDBOX_IDENTITY_OR_TOOL_MISSING")
        provider = tool.get("execution_provider")
        tool_id = tool.get("tool_id")
        if provider not in self.limits.allowed_providers:
            raise SandboxViolation("SANDBOX_PROVIDER_NOT_ALLOWED")
        if not isinstance(tool_id, str) or not self._TOOL_ID.fullmatch(tool_id):
            raise SandboxViolation("SANDBOX_TOOL_ID_INVALID")
        try:
            UUID(payload.get("organization_id", ""))
            UUID(payload.get("request_id", ""))
            UUID(payload.get("trace_id", ""))
            UUID(actor.get("user_id", ""))
        except (TypeError, ValueError, AttributeError) as exc:
            raise SandboxViolation("SANDBOX_TRUSTED_IDENTITY_INVALID") from exc
        if not isinstance(execution, dict) or not isinstance(
            execution.get("idempotency_key"), str
        ) or len(execution["idempotency_key"]) < 16:
            raise SandboxViolation("SANDBOX_IDEMPOTENCY_KEY_INVALID")
        if not isinstance(payload.get("input"), dict):
            raise SandboxViolation("SANDBOX_INPUT_INVALID")
        if self._encoded_size(payload) > self.limits.max_request_bytes:
            raise SandboxViolation("SANDBOX_REQUEST_TOO_LARGE")

    def validate_response(self, result: Any) -> None:
        value = result.model_dump(mode="json") if hasattr(result, "model_dump") else result
        if self._encoded_size(value) > self.limits.max_response_bytes:
            raise SandboxViolation("SANDBOX_RESPONSE_TOO_LARGE")
