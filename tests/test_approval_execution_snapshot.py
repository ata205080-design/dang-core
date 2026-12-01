import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.approvals import ApprovalStatus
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
    organization_id = uuid4()
    request_id = uuid4()
    requester_id = uuid4()
    snapshot = {
        "tool_id": "inventory.adjust",
        "tool_version": "1.2.0",
        "arguments": {"sku": "A-100", "quantity": 4},
        "idempotency_key": "idem-key-1234567890",
        "original_request_id": str(request_id),
        "organization_id": str(organization_id),
        "actor_user_id": str(requester_id),
    }
    result = await persistence.create_approval_request(
        organization_id=organization_id,
        request_id=request_id,
        requester_id=requester_id,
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



@pytest.mark.asyncio
async def test_get_approval_returns_pending_state_without_filtering_it_out():
    observed = []
    organization_id = uuid4()
    approval_id = uuid4()
    requester_id = uuid4()
    expires_at = datetime.now(UTC) + timedelta(minutes=10)
    row = {
        "id": str(approval_id),
        "organization_id": str(organization_id),
        "request_id": str(uuid4()),
        "requester_id": str(requester_id),
        "approver_id": None,
        "payload_fingerprint": "d" * 64,
        "tool_key": "inventory.adjust",
        "tool_version": "1.2.0",
        "status": "pending",
        "expires_at": expires_at.isoformat(),
    }

    def handler(request):
        observed.append(request)
        return httpx.Response(200, json=[row])

    persistence = SupabaseExecutionPersistence(
        SupabaseRestClient(
            project_url="https://project.supabase.co",
            secret_key="service-secret",
            transport=httpx.MockTransport(handler),
        )
    )

    approval = await persistence.get_approval(
        organization_id=organization_id,
        approval_id=approval_id,
    )

    assert approval is not None
    assert approval.status == ApprovalStatus.PENDING
    assert approval.approved is False
    assert approval.approver_id is None
    assert approval.approval_id == approval_id
    assert len(observed) == 1
    assert observed[0].url.params.get("status") is None
    assert observed[0].url.params.get("organization_id") == f"eq.{organization_id}"
    assert observed[0].url.params.get("id") == f"eq.{approval_id}"


@pytest.mark.asyncio
async def test_get_approval_request_snapshot_reads_service_only_snapshot_by_tenant_and_approval():
    observed = []
    organization_id = uuid4()
    approval_id = uuid4()
    snapshot = {
        "tool_id": "inventory.adjust",
        "tool_version": "1.2.0",
        "arguments": {"sku": "A-100"},
        "idempotency_key": "idem-key-1234567890",
        "original_request_id": str(uuid4()),
        "organization_id": str(organization_id),
        "actor_user_id": str(uuid4()),
    }

    def handler(request):
        observed.append(request)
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

    result = await persistence.get_approval_request_snapshot(
        organization_id=organization_id,
        approval_id=approval_id,
    )

    assert result == snapshot
    assert len(observed) == 1
    assert observed[0].url.path.endswith("/rest/v1/approval_execution_payloads")
    assert observed[0].url.params.get("organization_id") == f"eq.{organization_id}"
    assert observed[0].url.params.get("approval_id") == f"eq.{approval_id}"
    assert observed[0].url.params.get("select") == "execution_snapshot"
    assert observed[0].headers["apikey"] == "service-secret"
