from __future__ import annotations

from typing import Protocol
from uuid import UUID

from dang.tools.contracts import ToolDefinition


class ToolRegistry(Protocol):
    async def get(self, organization_id: UUID, tool_id: str) -> ToolDefinition | None: ...


class InMemoryToolRegistry:
    """Development/test adapter. Production requires a tenant-scoped database adapter."""

    def __init__(self, tools: list[ToolDefinition] | None = None) -> None:
        self._tools = {(tool.organization_id, tool.tool_id): tool for tool in tools or []}

    async def get(self, organization_id: UUID, tool_id: str) -> ToolDefinition | None:
        return self._tools.get((organization_id, tool_id)) or self._tools.get((None, tool_id))
