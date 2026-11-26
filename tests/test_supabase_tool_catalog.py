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
async def test_supabase_registry_lists_only_enabled_tools_with_enabled_workflows():
    organization_id = uuid4()

    class ClientFake:
        async def select_many(self, table, params, *, max_rows):
            assert table == "tool_registry"
            assert params["organization_id"] == f"eq.{organization_id}"
            assert max_rows == 100
            return [{"tool_key": "hr.lookup"}, {"tool_key": "finance.report"}]

        async def select_one(self, table, params):
            if table == "tool_registry":
                tool_id = params["tool_key"].removeprefix("eq.")
                return {
                    "organization_id": str(organization_id),
                    "tool_key": tool_id,
                    "description": "A registered tool",
                    "is_enabled": True,
                    "risk_level": "low",
                    "required_roles": ["owner", "manager"],
                    "config": {
                        "workflow_key": f"{tool_id}.workflow",
                        "input_schema": {
                            "type": "object",
                            "properties": {},
                            "additionalProperties": False,
                        },
                    },
                }
            workflow_key = params["workflow_key"].removeprefix("eq.")
            if workflow_key == "finance.report.workflow":
                return None
            return {
                "workflow_key": workflow_key,
                "n8n_workflow_id": "n8n-workflow-1",
                "is_enabled": True,
                "risk_level": "low",
                "required_roles": ["owner", "manager"],
            }

    registry = SupabaseToolRegistry(ClientFake())
    definitions = await registry.list_available(organization_id)
    assert len(definitions) == 1
    assert definitions[0].tool_id == "hr.lookup"
    assert definitions[0].risk_level == RiskLevel.LOW
    assert definitions[0].organization_id == organization_id
