from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, Protocol

MessageRole = Literal["system", "user", "assistant"]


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
    input_cost_microusd_per_1k_tokens: int | None = None
    output_cost_microusd_per_1k_tokens: int | None = None

    def __post_init__(self) -> None:
        if not self.provider_id.strip() or not self.model_id.strip():
            raise ValueError("Provider and model IDs are required")
        if self.max_output_tokens < 1:
            raise ValueError("Provider output token capacity must be positive")
        for rate in (
            self.input_cost_microusd_per_1k_tokens,
            self.output_cost_microusd_per_1k_tokens,
        ):
            if rate is not None and not 0 <= rate <= 1_000_000_000_000:
                raise ValueError("Provider token cost rate is outside the supported range")


@dataclass(frozen=True)
class GenerationResponse:
    content: str
    provider_id: str
    model_id: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    finish_reason: str | None = None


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
