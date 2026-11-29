from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from dang.tools.contracts import ToolExecutionResult


class ProviderExecutor(Protocol):
    async def execute(self, payload: dict[str, Any]) -> ToolExecutionResult | Any: ...


class ProviderRoutingExecutor:
    """Route a validated tool payload to exactly one configured provider adapter.

    There is deliberately no implicit fallback: a missing or unconfigured provider
    is a hard failure rather than an opportunity to execute through another system.
    """

    _SUPPORTED_PROVIDERS = frozenset({"local", "api", "mcp", "n8n"})

    def __init__(self, adapters: Mapping[str, ProviderExecutor]) -> None:
        if not adapters:
            raise ValueError("At least one provider executor must be configured")
        unknown = set(adapters) - self._SUPPORTED_PROVIDERS
        if unknown:
            raise ValueError("Unsupported execution provider: " + ", ".join(sorted(unknown)))
        self._adapters = dict(adapters)

    async def execute(self, payload: dict[str, Any]) -> ToolExecutionResult | Any:
        tool = payload.get("tool")
        if not isinstance(tool, dict):
            raise ValueError("Executor payload must contain a tool object")
        provider = tool.get("execution_provider")
        if not isinstance(provider, str) or provider not in self._SUPPORTED_PROVIDERS:
            raise ValueError("Executor payload has no valid execution provider")
        adapter = self._adapters.get(provider)
        if adapter is None:
            raise ValueError("No executor is configured for provider: " + provider)
        return await adapter.execute(payload)
