from collections.abc import Awaitable, Callable
from typing import Any

AutomationHandler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


class AutomationRegistry:
    """In-process registry of native Python automation handlers."""

    def __init__(self) -> None:
        self._handlers: dict[str, AutomationHandler] = {}

    def register(self, name: str, handler: AutomationHandler) -> None:
        if name in self._handlers:
            raise ValueError(f"automation_already_registered:{name}")
        self._handlers[name] = handler

    async def execute(self, name: str, payload: dict[str, Any]) -> dict[str, Any]:
        handler = self._handlers.get(name)
        if handler is None:
            raise KeyError(f"automation_not_found:{name}")
        return await handler(payload)

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._handlers))


automations = AutomationRegistry()
