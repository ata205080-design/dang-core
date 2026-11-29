from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

MessageRole = Literal["system", "user", "assistant"]


@dataclass(frozen=True)
class ProviderUsageContext:
    """Trusted request identity for one provider call; never serialized to the model."""

    organization_id: UUID
    user_id: UUID
    request_id: UUID
    call_id: UUID
    call_purpose: Literal["planning", "final_response"]


@dataclass(frozen=True)
class ChatMessage:
    role: MessageRole
    content: str

    def __post_init__(self) -> None:
        if not self.content.strip():
            raise ValueError("Chat message content cannot be empty")


@dataclass(frozen=True)
class GenerationRequest:
    messages: tuple[ChatMessage, ...]
    task: str
    language: str
    data_classification: Literal["public", "internal", "confidential", "restricted"] = "internal"
    temperature: float = 0.2
    max_output_tokens: int = 2048
    response_schema: Mapping[str, object] | None = None
    usage_context: ProviderUsageContext | None = None

    def __post_init__(self) -> None:
        if not self.messages:
            raise ValueError("At least one chat message is required")
        if not self.task.strip():
            raise ValueError("Generation task is required")
        if not self.language.strip():
            raise ValueError("Generation language is required")
        if not 0 <= self.temperature <= 2:
            raise ValueError("Temperature must be between 0 and 2")
        if not 1 <= self.max_output_tokens <= 65536:
            raise ValueError("Maximum output tokens must be between 1 and 65536")
        if self.response_schema is not None and not isinstance(self.response_schema, Mapping):
            raise ValueError("Response schema must be an object")


@dataclass(frozen=True)
class ProviderCapabilities:
    provider_id: str
    model_id: str
    local: bool
    supported_tasks: frozenset[str]
    supported_languages: frozenset[str] = frozenset()
    supports_json_schema: bool = False
    max_output_tokens: int = 8192
    cost_rank: int = 5
    latency_rank: int = 5

    def __post_init__(self) -> None:
        if not self.provider_id.strip() or not self.model_id.strip():
            raise ValueError("Provider and model IDs are required")
        if self.max_output_tokens < 1:
            raise ValueError("Provider output token capacity must be positive")


@dataclass(frozen=True)
class ProviderUsageReceipt:
    """Provider-reported usage metadata; not a monetary charge or tenant ledger entry."""

    status: Literal["verified", "missing", "incomplete", "invalid"] = "missing"
    provider_response_id: str | None = None
    provider_model_version: str | None = None
    prompt_token_count: int | None = None
    candidates_token_count: int | None = None
    total_token_count: int | None = None
    cached_content_token_count: int | None = None
    thoughts_token_count: int | None = None
    tool_use_prompt_token_count: int | None = None
    traffic_type: str | None = None

    def __post_init__(self) -> None:
        counts = (
            self.prompt_token_count,
            self.candidates_token_count,
            self.total_token_count,
            self.cached_content_token_count,
            self.thoughts_token_count,
            self.tool_use_prompt_token_count,
        )
        if any(value is not None and (type(value) is not int or value < 0) for value in counts):
            raise ValueError(
                "Provider usage token counts must be non-negative integers"
            )
        if self.status == "verified":
            if any(
                value is None
                for value in (
                    self.prompt_token_count,
                    self.candidates_token_count,
                    self.total_token_count,
                )
            ):
                raise ValueError(
                    "Verified provider usage requires prompt, candidate and total counts"
                )
            known_components = (
                self.prompt_token_count
                + self.candidates_token_count
                + (self.tool_use_prompt_token_count or 0)
                + (self.thoughts_token_count or 0)
            )
            if self.total_token_count < known_components:
                raise ValueError(
                    "Provider total token count is smaller than its reported components"
                )


@dataclass(frozen=True)
class ProviderUsageEvent:
    """In-memory, non-billing usage event bound to authenticated request identity."""

    context: ProviderUsageContext
    provider_id: str
    model_id: str
    provider_model_version: str | None
    provider_response_id: str | None
    receipt: ProviderUsageReceipt
    observed_at: datetime


@dataclass(frozen=True)
class GenerationResponse:
    content: str
    provider_id: str
    model_id: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    finish_reason: str | None = None
    usage_receipt: ProviderUsageReceipt | None = None
    usage_event: ProviderUsageEvent | None = None


class LLMProvider(Protocol):
    @property
    def capabilities(self) -> ProviderCapabilities: ...

    async def generate(self, request: GenerationRequest) -> GenerationResponse: ...


class ProviderUnavailableError(RuntimeError):
    """A provider is temporarily unavailable and may be eligible for fallback."""


class ProviderRejectedError(RuntimeError):
    """A provider rejected the request; automatic fallback is not permitted."""


class ProviderResponseInvalidError(RuntimeError):
    """A provider returned a response that violates the adapter contract."""


def language_base_code(language: str) -> str:
    return language.replace("_", "-").split("-", 1)[0].lower()
