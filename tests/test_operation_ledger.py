from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.operation_ledger import (
    OperationClaimOutcome,
    OperationOutcome,
    SupabaseOperationLedger,
    canonical_operation_fingerprint,
)


def make_client(handler):
    return SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )


@pytest.mark.asyncio
async def test_accept_operation_sends_actor_scope_and_returns_created_operation():
    organization_id, actor_id, operation_id = uuid4(), uuid4(), uuid4()
    seen = []

    def handler(request):
        seen.append(request)
        assert request.url.path.endswith("/rpc/accept_agent_operation")
        import json
        body = json.loads(request.read())
        assert body["p_organization_id"] == str(organization_id)
        assert body["p_actor_user_id"] == str(actor_id)
        assert body["p_operation_type"] == "inventory.adjust"
        assert body["p_request_fingerprint_version"] == 1
        return httpx.Response(200, json={
            "outcome": "accepted",
            "operation_id": str(operation_id),
            "status": "accepted",
            "created": True,
        })

    result = await SupabaseOperationLedger(make_client(handler)).accept(
        organization_id=organization_id,
        actor_user_id=actor_id,
        operation_type="inventory.adjust",
        idempotency_key="inventory-adjust-000001",
        request_fingerprint_version=1,
        request_fingerprint="a" * 64,
        request_id="request-001",
        payload={"warehouse_id": "WH-1", "delta": 3},
    )

    assert result.outcome == OperationOutcome.ACCEPTED
    assert result.operation_id == operation_id
    assert result.created is True
    assert len(seen) == 1


@pytest.mark.asyncio
async def test_accept_operation_replay_and_conflict_are_distinct():
    operation_id = uuid4()
    responses = iter([
        {"outcome": "replayed", "operation_id": str(operation_id),
         "status": "succeeded", "result": {"updated": 3}, "created": False},
        {"outcome": "conflict"},
    ])

    def handler(request):
        return httpx.Response(200, json=next(responses))

    ledger = SupabaseOperationLedger(make_client(handler))
    args = {
        "organization_id": uuid4(),
        "actor_user_id": uuid4(),
        "operation_type": "inventory.adjust",
        "idempotency_key": "inventory-adjust-000002",
        "request_fingerprint_version": 1,
        "request_fingerprint": "b" * 64,
        "request_id": "request-002",
        "payload": {"delta": 3},
    }
    replay = await ledger.accept(**args)
    conflict = await ledger.accept(**args)

    assert replay.outcome == OperationOutcome.REPLAYED
    assert replay.result == {"updated": 3}
    assert conflict.outcome == OperationOutcome.CONFLICT
    assert conflict.operation_id is None


@pytest.mark.asyncio
async def test_claim_outbox_parses_fenced_lease():
    outbox_id, org_id, op_id, token = uuid4(), uuid4(), uuid4(), uuid4()
    expires = (datetime.now(UTC) + timedelta(seconds=60)).isoformat()

    def handler(request):
        assert request.url.path.endswith("/rpc/claim_agent_outbox")
        return httpx.Response(200, json=[{
            "id": str(outbox_id),
            "organization_id": str(org_id),
            "operation_id": str(op_id),
            "event_type": "agent.operation.accepted",
            "payload": {"operation_id": str(op_id)},
            "lease_token": str(token),
            "attempt_count": 1,
            "lease_expires_at": expires,
        }])

    leases = await SupabaseOperationLedger(make_client(handler)).claim_outbox(
        worker_id="outbox-worker-1"
    )
    assert len(leases) == 1
    assert leases[0].outbox_id == outbox_id
    assert leases[0].lease_token == token


@pytest.mark.asyncio
async def test_renew_outbox_lease_sends_fencing_token_and_duration():
    outbox_id, lease_token = uuid4(), uuid4()

    def handler(request):
        import json
        assert request.url.path.endswith("/rpc/renew_agent_outbox_lease")
        assert json.loads(request.read()) == {
            "p_outbox_id": str(outbox_id),
            "p_lease_token": str(lease_token),
            "p_lease_seconds": 90,
        }
        return httpx.Response(200, json=True)

    renewed = await SupabaseOperationLedger(make_client(handler)).renew_outbox_lease(
        outbox_id=outbox_id, lease_token=lease_token, lease_seconds=90
    )
    assert renewed is True


@pytest.mark.asyncio
async def test_renew_outbox_lease_rejects_non_boolean_rpc_response():
    client = make_client(
        lambda request: httpx.Response(200, json={"renewed": True})
    )
    with pytest.raises(TypeError, match="non-boolean"):
        await SupabaseOperationLedger(client).renew_outbox_lease(
            outbox_id=uuid4(), lease_token=uuid4()
        )


@pytest.mark.asyncio
async def test_claim_operation_requires_complete_lease_on_acquired():
    operation_id, token = uuid4(), uuid4()
    expires = (datetime.now(UTC) + timedelta(seconds=60)).isoformat()

    def handler(request):
        assert request.url.path.endswith("/rpc/claim_agent_operation")
        return httpx.Response(200, json={
            "outcome": "acquired",
            "operation_id": str(operation_id),
            "organization_id": str(uuid4()),
            "actor_user_id": str(uuid4()),
            "operation_type": "inventory.adjust",
            "idempotency_key": "inventory-adjust-000001",
            "status": "running",
            "lease_token": str(token),
            "lease_generation": 4,
            "lease_worker_id": "operation-worker-1",
            "lease_expires_at": expires,
            "attempt_count": 1,
            "payload": {"action": "adjust"},
        })

    result = await SupabaseOperationLedger(make_client(handler)).claim_operation(
        organization_id=uuid4(),
        operation_id=operation_id,
        worker_id="operation-worker-1",
    )
    assert result.outcome == OperationClaimOutcome.ACQUIRED
    assert result.lease_token == token
    assert result.lease_generation == 4
    assert result.lease_worker_id == "operation-worker-1"
    assert result.payload == {"action": "adjust"}


@pytest.mark.asyncio
async def test_expired_running_operation_is_reported_as_unknown_outcome():
    def handler(request):
        return httpx.Response(200, json={"outcome": "unknown_outcome"})

    result = await SupabaseOperationLedger(make_client(handler)).claim_operation(
        organization_id=uuid4(),
        operation_id=uuid4(),
        worker_id="recovery-worker",
    )
    assert result.outcome == OperationClaimOutcome.UNKNOWN_OUTCOME


@pytest.mark.asyncio
async def test_operation_completion_uses_lease_token_and_returns_fencing_result():
    organization_id, operation_id, token = uuid4(), uuid4(), uuid4()

    def handler(request):
        assert request.url.path.endswith("/rpc/complete_agent_operation")
        import json
        body = json.loads(request.read())
        assert body["p_lease_token"] == str(token)
        assert body["p_lease_generation"] == 4
        assert body["p_status"] == "succeeded"
        return httpx.Response(200, json=True)

    saved = await SupabaseOperationLedger(make_client(handler)).complete_operation(
        organization_id=organization_id,
        operation_id=operation_id,
        lease_token=token,
        lease_generation=4,
        status="succeeded",
        result={"updated": 3},
    )
    assert saved is True


@pytest.mark.asyncio
async def test_operation_completion_rejects_unknown_status_before_rpc():
    ledger = SupabaseOperationLedger(make_client(
        lambda request: httpx.Response(200, json=True)
    ))
    with pytest.raises(ValueError, match="status"):
        await ledger.complete_operation(
            organization_id=uuid4(),
            operation_id=uuid4(),
            lease_token=uuid4(),
            lease_generation=0,
            status="done",
        )


@pytest.mark.asyncio
async def test_operation_lease_renewal_is_bound_to_worker_and_generation():
    operation_id, token = uuid4(), uuid4()
    expires = (datetime.now(UTC) + timedelta(seconds=90)).isoformat()

    def handler(request):
        assert request.url.path.endswith("/rpc/renew_agent_operation_lease")
        import json
        body = json.loads(request.read())
        assert body["p_lease_generation"] == 7
        assert body["p_worker_id"] == "worker-a"
        return httpx.Response(200, json={
            "outcome": "acquired",
            "lease_generation": 7,
            "lease_expires_at": expires,
        })

    renewed = await SupabaseOperationLedger(make_client(handler)).renew_operation_lease(
        organization_id=uuid4(),
        operation_id=operation_id,
        worker_id="worker-a",
        lease_token=token,
        lease_generation=7,
    )
    assert renewed is not None
    assert renewed.isoformat() == datetime.fromisoformat(expires).isoformat()

@pytest.mark.asyncio
async def test_reconcile_expired_operations_returns_count():
    def handler(request):
        assert request.url.path.endswith("/rpc/reconcile_expired_agent_operations")
        return httpx.Response(200, json=3)

    count = await SupabaseOperationLedger(make_client(handler)).reconcile_expired_operations(
        limit=25
    )
    assert count == 3

def test_operation_fingerprint_is_canonical_and_bound_to_actor_and_operation_type():
    organization_id, actor_id = uuid4(), uuid4()
    payload = {"warehouse_id": "WH-1", "delta": 3}
    first = canonical_operation_fingerprint(
        organization_id=organization_id,
        actor_user_id=actor_id,
        operation_type="inventory.adjust",
        payload=payload,
    )
    same = canonical_operation_fingerprint(
        organization_id=organization_id,
        actor_user_id=actor_id,
        operation_type="inventory.adjust",
        payload={"delta": 3, "warehouse_id": "WH-1"},
    )
    other_actor = canonical_operation_fingerprint(
        organization_id=organization_id,
        actor_user_id=uuid4(),
        operation_type="inventory.adjust",
        payload=payload,
    )
    other_operation = canonical_operation_fingerprint(
        organization_id=organization_id,
        actor_user_id=actor_id,
        operation_type="inventory.delete",
        payload=payload,
    )
    assert first == same
    assert first != other_actor
    assert first != other_operation

@pytest.mark.asyncio
async def test_unknown_outcome_resolution_is_manager_scoped_rpc_only():
    organization_id, operation_id, resolver_id = uuid4(), uuid4(), uuid4()

    def handler(request):
        assert request.url.path.endswith("/rpc/resolve_unknown_agent_operation")
        import json
        body = json.loads(request.read())
        assert body["p_organization_id"] == str(organization_id)
        assert body["p_operation_id"] == str(operation_id)
        assert body["p_resolver_user_id"] == str(resolver_id)
        assert body["p_resolution"] == "succeeded"
        return httpx.Response(200, json=True)

    saved = await SupabaseOperationLedger(make_client(handler)).resolve_unknown_operation(
        organization_id=organization_id,
        operation_id=operation_id,
        resolver_user_id=resolver_id,
        resolution="succeeded",
        reason="Verified the external inventory ledger",
        result={"updated": 3},
    )
    assert saved is True


@pytest.mark.asyncio
async def test_unknown_outcome_resolution_rejects_nonterminal_resolution():
    ledger = SupabaseOperationLedger(make_client(
        lambda request: httpx.Response(200, json=True)
    ))
    with pytest.raises(ValueError, match="terminal"):
        await ledger.resolve_unknown_operation(
            organization_id=uuid4(),
            operation_id=uuid4(),
            resolver_user_id=uuid4(),
            resolution="retryable_failure",
            reason="Not verified",
        )


@pytest.mark.asyncio
async def test_get_operation_status_uses_user_token_and_returns_only_safe_status_fields():
    organization_id, operation_id = uuid4(), uuid4()
    seen = []

    def handler(request):
        seen.append(request)
        import json
        body = json.loads(request.read())
        assert request.url.path.endswith("/rpc/get_agent_operation_status")
        assert body == {
            "p_organization_id": str(organization_id),
            "p_operation_id": str(operation_id),
        }
        return httpx.Response(200, json={
            "operation_id": str(operation_id),
            "request_id": "request-123",
            "status": "succeeded",
            "result": {"updated": 2},
            "error_code": None,
            "created_at": "2026-11-29T10:00:00+00:00",
            "updated_at": "2026-11-29T10:00:03+00:00",
            "completed_at": "2026-11-29T10:00:03+00:00",
        })

    result = await SupabaseOperationLedger(make_client(handler)).get_status(
        organization_id=organization_id,
        operation_id=operation_id,
        access_token="user-access-token",
    )

    assert result["status"] == "succeeded"
    assert result["result"] == {"updated": 2}
    assert "payload" not in result
    assert "lease_token" not in result
    assert seen[0].headers["Authorization"] == "Bearer user-access-token"


@pytest.mark.asyncio
async def test_get_operation_status_returns_none_when_not_visible():
    ledger = SupabaseOperationLedger(make_client(
        lambda request: httpx.Response(200, json=None)
    ))
    result = await ledger.get_status(
        organization_id=uuid4(),
        operation_id=uuid4(),
        access_token="user-access-token",
    )
    assert result is None


@pytest.mark.asyncio
async def test_get_operation_status_rejects_unexpected_internal_fields():
    operation_id = uuid4()
    ledger = SupabaseOperationLedger(make_client(
        lambda request: httpx.Response(200, json={
            "operation_id": str(operation_id),
            "request_id": "request-123",
            "status": "succeeded",
            "result": {},
            "error_code": None,
            "created_at": "2026-11-29T10:00:00+00:00",
            "updated_at": "2026-11-29T10:00:03+00:00",
            "completed_at": "2026-11-29T10:00:03+00:00",
            "lease_token": "must-not-be-returned",
        })
    ))
    with pytest.raises(ValueError, match="unexpected field set"):
        await ledger.get_status(
            organization_id=uuid4(),
            operation_id=operation_id,
            access_token="user-access-token",
        )



@pytest.mark.asyncio
async def test_get_operation_status_rejects_nested_secret_bearing_results():
    operation_id = uuid4()
    ledger = SupabaseOperationLedger(make_client(
        lambda request: httpx.Response(200, json={
            "operation_id": str(operation_id),
            "request_id": "request-123",
            "status": "succeeded",
            "result": {"details": [{"api-token": "must-not-leak"}]},
            "error_code": None,
            "created_at": "2026-11-29T10:00:00+00:00",
            "updated_at": "2026-11-29T10:00:03+00:00",
            "completed_at": "2026-11-29T10:00:03+00:00",
        })
    ))
    with pytest.raises(ValueError, match="sensitive field"):
        await ledger.get_status(
            organization_id=uuid4(),
            operation_id=operation_id,
            access_token="user-access-token",
        )



@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("expires_at", "message"),
    [
        (datetime.now().isoformat(), "timezone-aware"),
        ((datetime.now(UTC) - timedelta(seconds=1)).isoformat(), "future"),
    ],
)
async def test_operation_lease_renewal_rejects_naive_or_expired_expiry(
    expires_at, message
):
    def handler(request):
        return httpx.Response(
            200,
            json={
                "outcome": "acquired",
                "lease_generation": 7,
                "lease_expires_at": expires_at,
            },
        )

    with pytest.raises(ValueError, match=message):
        await SupabaseOperationLedger(make_client(handler)).renew_operation_lease(
            organization_id=uuid4(),
            operation_id=uuid4(),
            worker_id="worker-a",
            lease_token=uuid4(),
            lease_generation=7,
        )
