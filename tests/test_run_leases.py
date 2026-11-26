from datetime import datetime, timezone
from uuid import uuid4

import httpx
import pytest

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.supabase_execution_persistence import (
    RunLeaseOutcome,
    SupabaseExecutionPersistence,
)


@pytest.mark.asyncio
async def test_claim_run_sends_tenant_scope_and_bounded_lease():
    organization_id, run_id, token = uuid4(), uuid4(), uuid4()

    def handler(request):
        import json
        body = json.loads(request.read())
        assert request.url.path.endswith("/rpc/claim_agent_run")
        assert body == {
            "p_organization_id": str(organization_id),
            "p_run_id": str(run_id),
            "p_worker_id": "worker-a",
            "p_lease_seconds": 45,
        }
        return httpx.Response(200, json={
            "outcome": "acquired", "worker_id": "worker-a",
            "lease_token": str(token), "expires_at": "2026-11-26T18:30:00+00:00",
        })

    client = SupabaseRestClient(
        project_url="https://project.supabase.co", secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    lease = await SupabaseExecutionPersistence(client).claim_run(
        organization_id=organization_id, run_id=run_id,
        worker_id=" worker-a ", lease_seconds=45,
    )
    assert lease.outcome == RunLeaseOutcome.ACQUIRED
    assert lease.lease_token == token
    assert lease.expires_at == datetime(2026, 11, 26, 18, 30, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_claim_run_rejects_invalid_lease_before_rpc():
    client = SupabaseRestClient(
        project_url="https://project.supabase.co", secret_key="test-secret"
    )
    with pytest.raises(ValueError, match="15 and 300"):
        await SupabaseExecutionPersistence(client).claim_run(
            organization_id=uuid4(), run_id=uuid4(),
            worker_id="worker-a", lease_seconds=5,
        )


@pytest.mark.asyncio
async def test_claim_run_returns_busy_without_token():
    client = SupabaseRestClient(
        project_url="https://project.supabase.co", secret_key="test-secret",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"outcome": "busy"})
        ),
    )
    lease = await SupabaseExecutionPersistence(client).claim_run(
        organization_id=uuid4(), run_id=uuid4(), worker_id="worker-b"
    )
    assert lease.outcome == RunLeaseOutcome.BUSY
    assert lease.lease_token is None


@pytest.mark.asyncio
async def test_renew_run_lease_rejects_stale_fencing_token():
    organization_id, run_id, token = uuid4(), uuid4(), uuid4()
    observed = []

    def handler(request):
        import json
        body = json.loads(request.read())
        observed.append(body["p_lease_token"])
        return httpx.Response(200, json={"outcome": "lost"})

    client = SupabaseRestClient(
        project_url="https://project.supabase.co", secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    lease = await SupabaseExecutionPersistence(client).renew_run_lease(
        organization_id=organization_id, run_id=run_id,
        worker_id="worker-a", lease_token=token,
    )
    assert observed == [str(token)]
    assert lease.outcome == RunLeaseOutcome.LOST


@pytest.mark.asyncio
async def test_release_run_lease_requires_worker_and_fencing_token():
    token = uuid4()
    observed = []

    def handler(request):
        import json
        observed.append(json.loads(request.read()))
        return httpx.Response(200, json=True)

    client = SupabaseRestClient(
        project_url="https://project.supabase.co", secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    released = await SupabaseExecutionPersistence(client).release_run_lease(
        organization_id=uuid4(), run_id=uuid4(),
        worker_id="worker-a", lease_token=token,
    )
    assert released is True
    assert observed[0]["p_lease_token"] == str(token)
    assert observed[0]["p_worker_id"] == "worker-a"
