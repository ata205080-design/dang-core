import pytest

from app.automation.registry import AutomationRegistry


@pytest.mark.asyncio
async def test_registry_executes_registered_handler():
    registry = AutomationRegistry()

    async def handler(payload: dict) -> dict:
        return {"received": payload["value"]}

    registry.register("example", handler)
    assert await registry.execute("example", {"value": 7}) == {"received": 7}


@pytest.mark.asyncio
async def test_registry_rejects_unknown_automation():
    registry = AutomationRegistry()
    with pytest.raises(KeyError, match="automation_not_found"):
        await registry.execute("missing", {})


def test_registry_rejects_duplicate_registration():
    registry = AutomationRegistry()

    async def handler(payload: dict) -> dict:
        return payload

    registry.register("example", handler)
    with pytest.raises(ValueError, match="automation_already_registered"):
        registry.register("example", handler)
