from __future__ import annotations

from typing import Protocol
from uuid import UUID

from dang.tools.contracts import ToolDefinition


class ToolRegistry(Protocol):
    async def get(self, organization_id: UUID, tool_id: str) -> ToolDefinition | None: ...

    async def list_available(self, organization_id: UUID) -> list[ToolDefinition]: ...


class InMemoryToolRegistry:
    """Development/test adapter. Production requires a tenant-scoped database adapter."""

    def __init__(self, tools: list[ToolDefinition] | None = None) -> None:
        self._tools = {(tool.organization_id, tool.tool_id): tool for tool in tools or []}

    async def get(self, organization_id: UUID, tool_id: str) -> ToolDefinition | None:
        return self._tools.get((organization_id, tool_id)) or self._tools.get((None, tool_id))

    async def list_available(self, organization_id: UUID) -> list[ToolDefinition]:
        selected: dict[str, ToolDefinition] = {}
        for (tool_organization_id, tool_id), tool in self._tools.items():
            if tool_organization_id in {None, organization_id}:
                existing = selected.get(tool_id)
                if existing is None or tool_organization_id == organization_id:
                    selected[tool_id] = tool
        return [tool for tool in selected.values() if tool.enabled]
