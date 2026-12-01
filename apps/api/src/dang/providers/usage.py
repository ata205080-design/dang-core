from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass

from dang.providers.contracts import (
    GenerationRequest,
    GenerationResponse,
    ProviderCapabilities,
)


@dataclass(frozen=True)
class ModelUsageSummary:
    model_calls: int
    input_tokens: int
    output_tokens: int
    unmetered_calls: int
    unpriced_calls: int
    estimated_cost_microusd: int

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class ModelUsageCollector:
    """Request-local usage accumulator; stores metadata, never prompt/output text."""

    def __init__(self) -> None:
        self._model_calls = 0
        self._input_tokens = 0
        self._output_tokens = 0
        self._unmetered_calls = 0
        self._unpriced_calls = 0
        self._estimated_cost_microusd = 0

    def record(
        self,
        request: GenerationRequest,
        response: GenerationResponse,
        capabilities: ProviderCapabilities,
    ) -> None:
        del request
        self._model_calls += 1
        input_tokens = response.input_tokens
        output_tokens = response.output_tokens
        if input_tokens is None or output_tokens is None:
            self._unmetered_calls += 1
            self._unpriced_calls += 1
            return
        if input_tokens < 0 or output_tokens < 0:
            self._unmetered_calls += 1
            self._unpriced_calls += 1
            return
        self._input_tokens += input_tokens
        self._output_tokens += output_tokens
        input_rate = capabilities.input_cost_microusd_per_1k_tokens
        output_rate = capabilities.output_cost_microusd_per_1k_tokens
        if input_rate is None or output_rate is None:
            self._unpriced_calls += 1
            return
        self._estimated_cost_microusd += (
            (input_tokens * input_rate + 999) // 1000
            + (output_tokens * output_rate + 999) // 1000
        )

    def summary(self) -> ModelUsageSummary:
        return ModelUsageSummary(
            model_calls=self._model_calls,
            input_tokens=self._input_tokens,
            output_tokens=self._output_tokens,
            unmetered_calls=self._unmetered_calls,
            unpriced_calls=self._unpriced_calls,
            estimated_cost_microusd=self._estimated_cost_microusd,
        )


_current_collector: ContextVar[ModelUsageCollector | None] = ContextVar(
    "dang_model_usage_collector", default=None
)


@contextmanager
def capture_model_usage() -> Iterator[ModelUsageCollector]:
    collector = ModelUsageCollector()
    token: Token = _current_collector.set(collector)
    try:
        yield collector
    finally:
        _current_collector.reset(token)


def record_generation_usage(
    request: GenerationRequest,
    response: GenerationResponse,
    capabilities: ProviderCapabilities,
) -> None:
    collector = _current_collector.get()
    if collector is not None:
        collector.record(request, response, capabilities)
