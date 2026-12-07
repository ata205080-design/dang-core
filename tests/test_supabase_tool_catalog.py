from uuid import uuid4

import httpx
import pytest

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.contracts import RiskLevel
from dang.tools.supabase_registry import SupabaseToolRegistry


@pytest.mark.asyncio
async def test_select_many_requires_tenant_filter_and_caps_rows():
    observed = []

    def handler(request):
        observed.append(request)
        return httpx.Response(200, json=[{"tool_key": "hr.lookup"}])

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
        transport=httpx.MockTransport(handler),
    )
    organization_id = uuid4()
    rows = await client.select_many(
        "tool_registry",
        {
            "select": "tool_key",
            "organization_id": f"eq.{organization_id}",
        },
        max_rows=20,
    )
    assert rows == [{"tool_key": "hr.lookup"}]
    assert observed[0].url.params["organization_id"] == f"eq.{organization_id}"
    assert observed[0].url.params["limit"] == "20"
    with pytest.raises(ValueError, match="organization_id"):
        await client.select_many("tool_registry", {"select": "tool_key"})


@pytest.mark.asyncio
async def test_supabase_registry_lists_only_enabled_tenant_tools():
    organization_id = uuid4()
    requested_tables = []

    class ClientFake:
        async def select_many(self, table, params, *, max_rows):
            requested_tables.append(table)
            assert table == "tool_registry"
            assert params["organization_id"] == f"eq.{organization_id}"
            assert max_rows == 100
            return [{"tool_key": "hr.lookup"}, {"tool_key": "finance.report"}]

        async def select_one(self, table, params):
            requested_tables.append(table)
            assert table == "tool_registry"
            tool_id = params["tool_key"].removeprefix("eq.")
            return {
                "organization_id": str(organization_id),
                "tool_key": tool_id,
                "description": "A registered tool",
                "is_enabled": True,
                "risk_level": "low",
                "required_roles": ["owner", "manager"],
                "config": {
                    "execution_provider": "local",
                    "execution_target_ref": f"local.{tool_id}",
                    "input_schema": {
                        "type": "object",
                        "properties": {},
                        "additionalProperties": False,
                    },
                },
            }

    registry = SupabaseToolRegistry(ClientFake())
    definitions = await registry.list_available(organization_id)
    assert len(definitions) == 2
    assert {definition.tool_id for definition in definitions} == {
        "hr.lookup",
        "finance.report",
    }
    assert all(definition.risk_level == RiskLevel.LOW for definition in definitions)
    assert all(definition.organization_id == organization_id for definition in definitions)
    assert requested_tables == ["tool_registry", "tool_registry", "tool_registry"]
