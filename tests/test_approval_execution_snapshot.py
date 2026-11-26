from uuid import uuid4

import httpx
import pytest

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.supabase_execution_persistence import SupabaseExecutionPersistence


@pytest.mark.asyncio
async def test_create_approval_persists_exact_execution_snapshot():
    observed = []
    approval_id = uuid4()

    def handler(request):
        observed.append(request)
        return httpx.Response(200, json=str(approval_id))

    persistence = SupabaseExecutionPersistence(
        SupabaseRestClient(
            project_url="https://project.supabase.co",
            secret_key="service-secret",
            transport=httpx.MockTransport(handler),
        )
    )
    snapshot = {
        "tool_id": "inventory.adjust",
        "tool_version": "1.2.0",
        "arguments": {"sku": "A-100", "quantity": 4},
        "idempotency_key": "idem-key-1234567890",
    }
    result = await persistence.create_approval_request(
        organization_id=uuid4(),
        request_id=uuid4(),
        requester_id=uuid4(),
        tool_id="inventory.adjust",
        tool_version="1.2.0",
        payload_fingerprint="a" * 64,
        expires_at=__import__("datetime").datetime.now(
            __import__("datetime").UTC
        ) + __import__("datetime").timedelta(minutes=15),
        execution_snapshot=snapshot,
    )

    assert result == approval_id
    assert len(observed) == 1
    assert observed[0].url.path.endswith("/rpc/create_approval_request")
    import json

    sent = json.loads(observed[0].read())
    assert sent["p_execution_snapshot"] == snapshot
    assert sent["p_tool_key"] == "inventory.adjust"


@pytest.mark.asyncio
async def test_get_approval_snapshot_reads_private_service_payload():
    approval_id = uuid4()
    organization_id = uuid4()
    snapshot = {
        "tool_id": "inventory.adjust",
        "tool_version": "1.2.0",
        "arguments": {"sku": "A-100"},
        "idempotency_key": "idem-key-1234567890",
    }

    def handler(request):
        assert request.url.path.endswith("/approval_execution_payloads")
        assert request.headers["apikey"] == "service-secret"
        return httpx.Response(
            200,
            json=[{"execution_snapshot": snapshot}],
        )

    persistence = SupabaseExecutionPersistence(
        SupabaseRestClient(
            project_url="https://project.supabase.co",
            secret_key="service-secret",
            transport=httpx.MockTransport(handler),
        )
    )
    result = await persistence.get_approval_execution_snapshot(
        organization_id=organization_id,
        approval_id=approval_id,
    )
    assert result == snapshot
