from uuid import uuid4

import httpx
import pytest

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.supabase_execution_persistence import SupabaseExecutionPersistence


@pytest.mark.asyncio
async def test_record_run_step_persists_provider_target_and_external_execution():
    organization_id, run_id, lease_token = uuid4(), uuid4(), uuid4()

    def handler(request):
        import json

        body = json.loads(request.read())
        assert request.url.path.endswith("/rpc/record_agent_run_step")
        assert body["p_execution_target_ref"] == "mcp.inventory.read"
        assert body["p_external_execution_id"] == "external-exec-42"
        assert body["p_lease_token"] == str(lease_token)
        return httpx.Response(200, json=True)

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    saved = await SupabaseExecutionPersistence(client).record_run_step(
        organization_id=organization_id,
        run_id=run_id,
        step_index=0,
        step_type="tool_execution",
        status="running",
        input_snapshot={"tool_id": "inventory.read"},
        execution_target_ref="mcp.inventory.read",
        idempotency_key="inventory-read-0000001",
        external_execution_id="external-exec-42",
        lease_token=lease_token,
    )
    assert saved is True


@pytest.mark.asyncio
async def test_record_run_step_rejects_invalid_execution_target_ref():
    client = SupabaseRestClient(project_url="https://project.supabase.co", secret_key="test-secret")
    with pytest.raises(ValueError, match="Execution target reference"):
        await SupabaseExecutionPersistence(client).record_run_step(
            organization_id=uuid4(),
            run_id=uuid4(),
            step_index=0,
            step_type="tool_execution",
            status="running",
            input_snapshot={},
            execution_target_ref="",
        )
