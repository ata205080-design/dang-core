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
