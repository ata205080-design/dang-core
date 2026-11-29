from uuid import uuid4

import httpx
import pytest
from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.supabase_execution_persistence import (
    ReservationOutcome,
    SupabaseExecutionPersistence,
)


@pytest.mark.asyncio
async def test_reserve_idempotency_uses_tenant_scoped_rpc():
    organization_id = uuid4()
    observed = []

    def handler(request):
        observed.append(request)
        assert request.url.path.endswith("/rpc/reserve_execution_idempotency")
        assert request.headers["apikey"] == "test-secret"
        return httpx.Response(200, json={"outcome": "acquired", "record_id": str(uuid4()), "lease_token": str(uuid4())})

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    result = await SupabaseExecutionPersistence(client).reserve_idempotency(
        organization_id=organization_id,
        idempotency_key="request-idempotency-0001",
        request_id="run-request-1",
        payload_fingerprint="a" * 64,
    )

    assert result.outcome == ReservationOutcome.ACQUIRED
    assert result.record_id is not None
    assert result.lease_token is not None
    assert observed[0].read() is not None


@pytest.mark.asyncio
async def test_reserve_idempotency_returns_conflict_without_retrying_execution():
    def handler(request):
        return httpx.Response(200, json={"outcome": "conflict"})

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    result = await SupabaseExecutionPersistence(client).reserve_idempotency(
        organization_id=uuid4(),
        idempotency_key="request-idempotency-0002",
        request_id="run-request-2",
        payload_fingerprint="b" * 64,
    )
    assert result.outcome == ReservationOutcome.CONFLICT


@pytest.mark.asyncio
async def test_complete_idempotency_rejects_non_terminal_status():
    client = SupabaseRestClient(project_url="https://project.supabase.co", secret_key="test-secret")
    with pytest.raises(ValueError, match="terminal"):
        await SupabaseExecutionPersistence(client).complete_idempotency(
            organization_id=uuid4(),
            idempotency_key="request-idempotency-0003",
            payload_fingerprint="c" * 64,
            lease_token=uuid4(),
            status="accepted",
            response={"status": "accepted"},
        )


@pytest.mark.asyncio
async def test_complete_idempotency_calls_rpc_and_checks_boolean():
    def handler(request):
        assert request.url.path.endswith("/rpc/complete_execution_idempotency")
        import json as json_module
        assert json_module.loads(request.read())["p_lease_token"] == str(lease_token)
        return httpx.Response(200, json=True)

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    lease_token = uuid4()
    completed = await SupabaseExecutionPersistence(client).complete_idempotency(
        organization_id=uuid4(),
        idempotency_key="request-idempotency-0004",
        payload_fingerprint="d" * 64,
        lease_token=lease_token,
        status="succeeded",
        response={"status": "succeeded"},
    )
    assert completed is True


@pytest.mark.asyncio
async def test_record_run_step_persists_recovery_snapshot_and_external_execution():
    organization_id, run_id, lease_token = uuid4(), uuid4(), uuid4()
    import json

    def handler(request):
        assert request.url.path.endswith("/rpc/record_agent_run_step")
        body = json.loads(request.read())
        assert body["p_organization_id"] == str(organization_id)
        assert body["p_run_id"] == str(run_id)
        assert body["p_step_index"] == 0
        assert body["p_external_execution_id"] == "n8n-exec-42"
        assert body["p_workflow_id"] == "workflow-42"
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
        status="succeeded",
        input_snapshot={"tool_id": "inventory.read", "arguments": {"warehouse_id": "WH-1"}},
        output_snapshot={"count": 3},
        idempotency_key="inventory-read-0000001",
        external_execution_id="n8n-exec-42",
        workflow_id="workflow-42",
        lease_token=lease_token,
    )
    assert saved is True


@pytest.mark.asyncio
async def test_get_run_resume_state_validates_ordered_contiguous_steps():
    organization_id, run_id = uuid4(), uuid4()

    def handler(request):
        assert request.url.path.endswith("/rpc/get_agent_run_resume_state")
        return httpx.Response(200, json={"run_id": str(run_id), "steps": [
            {"step_index": 0, "status": "succeeded"},
            {"step_index": 1, "status": "failed"},
        ]})

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    state = await SupabaseExecutionPersistence(client).get_run_resume_state(
        organization_id=organization_id, run_id=run_id
    )
    assert [step["status"] for step in state["steps"]] == ["succeeded", "failed"]


@pytest.mark.asyncio
async def test_record_run_step_rejects_invalid_status_before_rpc():
    client = SupabaseRestClient(project_url="https://project.supabase.co", secret_key="test-secret")
    with pytest.raises(ValueError, match="status"):
        await SupabaseExecutionPersistence(client).record_run_step(
            organization_id=uuid4(), run_id=uuid4(), step_index=0,
            step_type="tool_execution", status="complete", input_snapshot={},
        )



@pytest.mark.asyncio
async def test_renew_idempotency_lease_calls_fenced_rpc():
    organization_id, lease_token = uuid4(), uuid4()
    import json

    def handler(request):
        assert request.url.path.endswith("/rpc/renew_execution_idempotency_lease")
        body = json.loads(request.read())
        assert body["p_organization_id"] == str(organization_id)
        assert body["p_idempotency_key"] == "long-running-operation-0001"
        assert body["p_payload_fingerprint"] == "e" * 64
        assert body["p_lease_token"] == str(lease_token)
        assert body["p_lease_seconds"] == 180
        return httpx.Response(200, json=True)

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    renewed = await SupabaseExecutionPersistence(client).renew_idempotency_lease(
        organization_id=organization_id,
        idempotency_key="long-running-operation-0001",
        payload_fingerprint="e" * 64,
        lease_token=lease_token,
        lease_seconds=180,
    )
    assert renewed is True


@pytest.mark.asyncio
async def test_renew_idempotency_lease_rejects_unbounded_duration_before_rpc():
    client = SupabaseRestClient(
        project_url="https://project.supabase.co", secret_key="test-secret"
    )
    with pytest.raises(ValueError, match="between 15 and 300"):
        await SupabaseExecutionPersistence(client).renew_idempotency_lease(
            organization_id=uuid4(),
            idempotency_key="long-running-operation-0002",
            payload_fingerprint="f" * 64,
            lease_token=uuid4(),
            lease_seconds=301,
        )


@pytest.mark.asyncio
async def test_mark_idempotency_accepted_persists_only_accepted_response():
    import json

    organization_id, lease_token = uuid4(), uuid4()

    def handler(request):
        assert request.url.path.endswith("/rpc/mark_execution_idempotency_accepted")
        body = json.loads(request.read())
        assert body["p_organization_id"] == str(organization_id)
        assert body["p_lease_token"] == str(lease_token)
        assert body["p_response"]["status"] == "accepted"
        return httpx.Response(200, json=True)

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    saved = await SupabaseExecutionPersistence(client).mark_idempotency_accepted(
        organization_id=organization_id,
        idempotency_key="accepted-operation-0001",
        payload_fingerprint="a" * 64,
        lease_token=lease_token,
        response={"status": "accepted", "workflow_execution_id": "n8n-42"},
    )
    assert saved is True


@pytest.mark.asyncio
async def test_mark_idempotency_accepted_rejects_non_accepted_response_before_rpc():
    client = SupabaseRestClient(
        project_url="https://project.supabase.co", secret_key="test-secret"
    )
    with pytest.raises(ValueError, match="accepted"):
        await SupabaseExecutionPersistence(client).mark_idempotency_accepted(
            organization_id=uuid4(),
            idempotency_key="accepted-operation-0002",
            payload_fingerprint="b" * 64,
            lease_token=uuid4(),
            response={"status": "succeeded"},
        )
