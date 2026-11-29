from __future__ import annotations

from uuid import uuid4

import httpx
import pytest

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.contracts import RiskLevel
from dang.tools.supabase_registry import SupabaseToolRegistry


def _registry_client(
    organization_id,
    *,
    tool_risk="low",
    workflow_risk="low",
    tool_roles=None,
    workflow_roles=None,
):
    def handler(request):
        if request.url.path.endswith("/tool_registry"):
            return httpx.Response(
                200,
                json=[
                    {
                        "organization_id": str(organization_id),
                        "tool_key": "inventory.read",
                        "description": "Read inventory",
                        "is_enabled": True,
                        "risk_level": tool_risk,
                        "required_roles": tool_roles or ["operator"],
                        "config": {
                            "workflow_key": "inventory.read",
                            "version": "1.2.0",
                            "input_schema": {
                                "type": "object",
                                "properties": {"warehouse_id": {"type": "string"}},
                                "required": ["warehouse_id"],
                                "additionalProperties": False,
                            },
                        },
                    }
                ],
            )
        return httpx.Response(
            200,
            json=[
                {
                    "workflow_key": "inventory.read",
                    "n8n_workflow_id": "wf-123",
                    "is_enabled": True,
                    "risk_level": workflow_risk,
                    "required_roles": workflow_roles or ["operator"],
                }
            ],
        )

    return SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )


@pytest.mark.asyncio
async def test_registry_loads_tool_and_organization_workflow():
    organization_id = uuid4()
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path.endswith("/tool_registry"):
            assert request.url.params["organization_id"] == f"eq.{organization_id}"
            return httpx.Response(
                200,
                json=[
                    {
                        "organization_id": str(organization_id),
                        "tool_key": "inventory.read",
                        "description": "Read inventory",
                        "is_enabled": True,
                        "risk_level": "low",
                        "required_roles": ["operator", "manager"],
                        "config": {
                            "workflow_key": "inventory.read",
                            "version": "1.2.0",
                            "input_schema": {
                                "type": "object",
                                "properties": {"warehouse_id": {"type": "string"}},
                                "required": ["warehouse_id"],
                                "additionalProperties": False,
                            },
                        },
                    }
                ],
            )
        assert request.url.path.endswith("/workflow_registry")
        assert request.url.params["organization_id"] == f"eq.{organization_id}"
        return httpx.Response(
            200,
            json=[
                {
                    "workflow_key": "inventory.read",
                    "n8n_workflow_id": "wf-123",
                    "is_enabled": True,
                    "risk_level": "low",
                    "required_roles": ["operator"],
                }
            ],
        )

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    tool = await SupabaseToolRegistry(client).get(organization_id, "inventory.read")

    assert tool is not None
    assert tool.tool_id == "inventory.read"
    assert tool.workflow_id == "wf-123"
    assert tool.version == "1.2.0"
    assert tool.risk_level == RiskLevel.LOW
    assert tool.allowed_roles == {"operator"}
    assert len(requests) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["local", "api", "mcp"])
async def test_registry_loads_non_n8n_provider_without_workflow_lookup(provider):
    organization_id = uuid4()
    requested_paths = []

    def handler(request):
        requested_paths.append(request.url.path)
        assert request.url.path.endswith("/tool_registry")
        assert request.url.params["organization_id"] == f"eq.{organization_id}"
        return httpx.Response(
            200,
            json=[
                {
                    "organization_id": str(organization_id),
                    "tool_key": "inventory.read",
                    "description": "Read inventory",
                    "is_enabled": True,
                    "risk_level": "low",
                    "required_roles": ["operator", "manager"],
                    "config": {
                        "execution_provider": provider,
                        "execution_target_ref": "approved-target-v1",
                        "version": "1.0.0",
                        "input_schema": {
                            "type": "object",
                            "properties": {"warehouse_id": {"type": "string"}},
                            "required": ["warehouse_id"],
                            "additionalProperties": False,
                        },
                    },
                }
            ],
        )

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    tool = await SupabaseToolRegistry(client).get(organization_id, "inventory.read")

    assert tool is not None
    assert tool.execution_provider == provider
    assert tool.execution_target_ref == "approved-target-v1"
    assert tool.workflow_id is None
    assert tool.allowed_roles == {"operator", "manager"}
    assert requested_paths == ["/rest/v1/tool_registry"]


@pytest.mark.asyncio
async def test_registry_rejects_non_n8n_provider_without_target_reference():
    organization_id = uuid4()

    def handler(request):
        return httpx.Response(
            200,
            json=[
                {
                    "organization_id": str(organization_id),
                    "tool_key": "inventory.read",
                    "description": "Read inventory",
                    "is_enabled": True,
                    "risk_level": "low",
                    "required_roles": ["operator"],
                    "config": {
                        "execution_provider": "api",
                        "version": "1.0.0",
                        "input_schema": {
                            "type": "object",
                            "additionalProperties": False,
                        },
                    },
                }
            ],
        )

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(ValueError, match="execution_target_ref"):
        await SupabaseToolRegistry(client).get(organization_id, "inventory.read")


@pytest.mark.asyncio
async def test_registry_rejects_unknown_execution_provider():
    organization_id = uuid4()

    def handler(request):
        return httpx.Response(
            200,
            json=[
                {
                    "organization_id": str(organization_id),
                    "tool_key": "inventory.read",
                    "description": "Read inventory",
                    "is_enabled": True,
                    "risk_level": "low",
                    "required_roles": ["operator"],
                    "config": {
                        "execution_provider": "shell",
                        "input_schema": {
                            "type": "object",
                            "additionalProperties": False,
                        },
                    },
                }
            ],
        )

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(ValueError, match="unsupported execution_provider"):
        await SupabaseToolRegistry(client).get(organization_id, "inventory.read")


@pytest.mark.asyncio
async def test_registry_returns_none_when_workflow_is_disabled():
    organization_id = uuid4()

    def handler(request):
        if request.url.path.endswith("/tool_registry"):
            return httpx.Response(
                200,
                json=[
                    {
                        "organization_id": str(organization_id),
                        "tool_key": "inventory.read",
                        "description": "Read inventory",
                        "is_enabled": True,
                        "risk_level": "low",
                        "required_roles": ["operator"],
                        "config": {
                            "workflow_key": "inventory.read",
                            "input_schema": {
                                "type": "object",
                                "additionalProperties": False,
                            },
                        },
                    }
                ],
            )
        return httpx.Response(200, json=[])

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    assert await SupabaseToolRegistry(client).get(organization_id, "inventory.read") is None


@pytest.mark.asyncio
async def test_registry_does_not_return_tools_from_other_organizations():
    organization_id = uuid4()
    requested_orgs = []

    def handler(request):
        requested_orgs.append(request.url.params.get("organization_id"))
        return httpx.Response(200, json=[])

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    assert await SupabaseToolRegistry(client).get(organization_id, "inventory.read") is None
    assert requested_orgs == [f"eq.{organization_id}"]


@pytest.mark.asyncio
async def test_registry_rejects_workflow_with_lower_risk_than_tool():
    organization_id = uuid4()
    registry = SupabaseToolRegistry(
        _registry_client(
            organization_id,
            tool_risk="high",
            workflow_risk="medium",
            tool_roles=["manager"],
            workflow_roles=["manager"],
        )
    )

    with pytest.raises(ValueError, match="risk level is lower"):
        await registry.get(organization_id, "inventory.read")


@pytest.mark.asyncio
async def test_registry_denies_when_tool_and_workflow_roles_do_not_overlap():
    organization_id = uuid4()
    registry = SupabaseToolRegistry(
        _registry_client(
            organization_id,
            tool_roles=["operator"],
            workflow_roles=["manager"],
        )
    )

    assert await registry.get(organization_id, "inventory.read") is None


@pytest.mark.asyncio
async def test_supabase_client_rejects_queries_without_tenant_filter():
    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
    )
    with pytest.raises(ValueError, match="organization_id"):
        await client.select_one("tool_registry", {"select": "*"})
