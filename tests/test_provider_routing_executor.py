from types import SimpleNamespace

import pytest

from dang.tools.adapters.routing import ProviderRoutingExecutor


class RecordingExecutor:
    def __init__(self, name):
        self.name = name
        self.calls = []

    async def execute(self, payload):
        self.calls.append(payload)
        return SimpleNamespace(status="succeeded", result={"provider": self.name})


@pytest.mark.asyncio
async def test_provider_router_dispatches_to_exact_selected_adapter():
    local = RecordingExecutor("local")
    api = RecordingExecutor("api")
    router = ProviderRoutingExecutor({"local": local, "api": api})
    payload = {"tool": {"tool_id": "inventory.read", "execution_provider": "api"}}

    result = await router.execute(payload)

    assert result.result == {"provider": "api"}
    assert api.calls == [payload]
    assert local.calls == []


@pytest.mark.asyncio
async def test_provider_router_does_not_fallback_when_provider_is_unconfigured():
    local = RecordingExecutor("local")
    router = ProviderRoutingExecutor({"local": local})
    payload = {"tool": {"tool_id": "inventory.read", "execution_provider": "mcp"}}

    result = await router.execute(payload)

    assert result.status == "failed"
    assert result.error_code == "PROVIDER_NOT_CONFIGURED"
    assert local.calls == []


@pytest.mark.asyncio
async def test_provider_router_rejects_missing_or_invalid_provider():
    router = ProviderRoutingExecutor({"local": RecordingExecutor("local")})

    with pytest.raises(ValueError, match="no valid execution provider"):
        await router.execute({"tool": {"tool_id": "inventory.read"}})

    with pytest.raises(ValueError, match="tool object"):
        await router.execute({"tool": "inventory.read"})


def test_provider_router_rejects_unknown_adapter_names():
    with pytest.raises(ValueError, match="Unsupported execution provider"):
        ProviderRoutingExecutor({"shell": RecordingExecutor("shell")})


@pytest.mark.asyncio
async def test_empty_provider_router_fails_closed_without_external_dependencies():
    router = ProviderRoutingExecutor({})
    payload = {"tool": {"tool_id": "inventory.read", "execution_provider": "unsupported"}}

    result = await router.execute(payload)

    assert result.status == "failed"
    assert result.error_code == "PROVIDER_NOT_CONFIGURED"



@pytest.mark.asyncio
async def test_provider_router_dispatches_mcp_only_to_mcp_adapter():
    mcp = RecordingExecutor("mcp")
    api = RecordingExecutor("api")
    router = ProviderRoutingExecutor({"mcp": mcp, "api": api})
    payload = {
        "tool": {
            "tool_id": "inventory.adjust",
            "execution_provider": "mcp",
        }
    }

    result = await router.execute(payload)

    assert result.result == {"provider": "mcp"}
    assert mcp.calls == [payload]
    assert api.calls == []
