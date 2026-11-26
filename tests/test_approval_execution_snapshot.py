import json
from datetime import UTC, datetime, timedelta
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
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
        execution_snapshot=snapshot,
    )

    assert result == approval_id
    assert len(observed) == 1
    assert observed[0].url.path.endswith("/rpc/create_approval_request")
    sent = json.loads(observed[0].read())
    assert sent["p_execution_snapshot"] == snapshot
    assert sent["p_tool_key"] == "inventory.adjust"


@pytest.mark.asyncio
async def test_snapshot_rpc_checks_approved_requester_and_tool_binding():
    observed = []
    organization_id = uuid4()
    approval_id = uuid4()
    requester_id = uuid4()
    snapshot = {
        "tool_id": "inventory.adjust",
        "tool_version": "1.2.0",
        "arguments": {"sku": "A-100"},
        "idempotency_key": "idem-key-1234567890",
    }

    def handler(request):
        observed.append(request)
        return httpx.Response(200, json=snapshot)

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
        requester_id=requester_id,
        tool_id="inventory.adjust",
        tool_version="1.2.0",
        payload_fingerprint="b" * 64,
    )

    assert result == snapshot
    assert len(observed) == 1
    assert observed[0].url.path.endswith(
        "/rpc/get_approved_approval_execution_snapshot"
    )
    assert observed[0].headers["apikey"] == "service-secret"
    sent = json.loads(observed[0].read())
    assert sent["p_organization_id"] == str(organization_id)
    assert sent["p_approval_id"] == str(approval_id)
    assert sent["p_requester_id"] == str(requester_id)
    assert sent["p_payload_fingerprint"] == "b" * 64


@pytest.mark.asyncio
async def test_snapshot_rpc_returns_none_when_approval_is_not_valid():
    persistence = SupabaseExecutionPersistence(
        SupabaseRestClient(
            project_url="https://project.supabase.co",
            secret_key="service-secret",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, content=b"null")
            ),
        )
    )
    result = await persistence.get_approval_execution_snapshot(
        organization_id=uuid4(),
        approval_id=uuid4(),
        requester_id=uuid4(),
        tool_id="inventory.adjust",
        tool_version="1.2.0",
        payload_fingerprint="c" * 64,
    )
    assert result is None
