from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.supabase_execution_persistence import (
    ReservationOutcome,
    RunLeaseOutcome,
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
        status="succeeded",
        input_snapshot={"tool_id": "inventory.read", "arguments": {"warehouse_id": "WH-1"}},
        output_snapshot={"count": 3},
        idempotency_key="inventory-read-0000001",
        external_execution_id="external-exec-42",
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
async def test_get_run_resume_state_rejects_boolean_step_indexes():
    organization_id, run_id = uuid4(), uuid4()

    def handler(request):
        assert request.url.path.endswith("/rpc/get_agent_run_resume_state")
        return httpx.Response(200, json={
            "run_id": str(run_id),
            "steps": [{"step_index": False, "status": "succeeded"}],
        })

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(ValueError, match="non-contiguous or invalid"):
        await SupabaseExecutionPersistence(client).get_run_resume_state(
            organization_id=organization_id, run_id=run_id
        )


@pytest.mark.asyncio
async def test_record_run_step_rejects_boolean_step_index_before_rpc():
    client = SupabaseRestClient(
        project_url="https://project.supabase.co", secret_key="test-secret"
    )
    with pytest.raises(ValueError, match="non-negative integer"):
        await SupabaseExecutionPersistence(client).record_run_step(
            organization_id=uuid4(), run_id=uuid4(), step_index=True,
            step_type="tool_execution", status="pending", input_snapshot={},
        )



@pytest.mark.asyncio
async def test_claim_run_rejects_acquired_lease_without_worker_identity():
    def handler(request):
        return httpx.Response(200, json={
            "outcome": "acquired",
            "lease_token": str(uuid4()),
            "expires_at": (datetime.now(UTC) + timedelta(seconds=60)).isoformat(),
        })

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(ValueError, match="worker identity"):
        await SupabaseExecutionPersistence(client).claim_run(
            organization_id=uuid4(), run_id=uuid4(), worker_id="worker-1"
        )


@pytest.mark.asyncio
async def test_claim_run_rejects_naive_lease_expiry():
    def handler(request):
        return httpx.Response(200, json={
            "outcome": "acquired",
            "lease_token": str(uuid4()),
            "worker_id": "worker-1",
            "expires_at": "2030-01-01T00:00:00",
        })

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(ValueError, match="timezone-aware"):
        await SupabaseExecutionPersistence(client).claim_run(
            organization_id=uuid4(), run_id=uuid4(), worker_id="worker-1"
        )


@pytest.mark.asyncio
async def test_claim_run_rejects_malformed_lease_token():
    def handler(request):
        return httpx.Response(200, json={
            "outcome": "acquired",
            "lease_token": "not-a-uuid",
            "worker_id": "worker-1",
            "expires_at": (datetime.now(UTC) + timedelta(seconds=60)).isoformat(),
        })

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(ValueError, match="malformed token"):
        await SupabaseExecutionPersistence(client).claim_run(
            organization_id=uuid4(), run_id=uuid4(), worker_id="worker-1"
        )


@pytest.mark.asyncio
async def test_claim_run_accepts_complete_timezone_aware_lease():
    expected_token = uuid4()
    expected_expiry = datetime.now(UTC) + timedelta(seconds=60)

    def handler(request):
        return httpx.Response(200, json={
            "outcome": "acquired",
            "lease_token": str(expected_token),
            "worker_id": "worker-1",
            "expires_at": expected_expiry.isoformat(),
        })

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    result = await SupabaseExecutionPersistence(client).claim_run(
        organization_id=uuid4(), run_id=uuid4(), worker_id="worker-1"
    )
    assert result.outcome == RunLeaseOutcome.ACQUIRED
    assert result.lease_token == expected_token
    assert result.worker_id == "worker-1"
    assert result.expires_at == expected_expiry


@pytest.mark.asyncio
async def test_create_or_get_agent_run_calls_actor_bound_rpc():
    organization_id, actor_id, request_id, run_id = uuid4(), uuid4(), uuid4(), uuid4()
    fingerprint = "a" * 64

    def handler(request):
        import json
        assert request.url.path.endswith("/rpc/create_or_get_agent_run")
        body = json.loads(request.read())
        assert body == {
            "p_organization_id": str(organization_id),
            "p_actor_user_id": str(actor_id),
            "p_request_id": str(request_id),
            "p_request_fingerprint_version": 1,
            "p_request_fingerprint": fingerprint,
        }
        return httpx.Response(200, json={
            "outcome": "created", "run_id": str(run_id), "status": "queued"
        })

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    from dang.tools.supabase_execution_persistence import AgentRunCreateOutcome

    result = await SupabaseExecutionPersistence(client).create_or_get_agent_run(
        organization_id=organization_id,
        actor_id=actor_id,
        request_id=request_id,
        request_fingerprint=fingerprint,
    )
    assert result.outcome == AgentRunCreateOutcome.CREATED
    assert result.run_id == run_id
    assert result.status == "queued"


@pytest.mark.asyncio
async def test_create_or_get_agent_run_returns_replay_and_conflict_without_identity_leak():
    from dang.tools.supabase_execution_persistence import AgentRunCreateOutcome

    outcomes = iter([
        {"outcome": "replayed", "run_id": str(uuid4()), "status": "running"},
        {"outcome": "actor_conflict"},
        {"outcome": "conflict"},
    ])

    def handler(request):
        return httpx.Response(200, json=next(outcomes))

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    persistence = SupabaseExecutionPersistence(client)
    common = {
        "organization_id": uuid4(),
        "actor_id": uuid4(),
        "request_id": uuid4(),
        "request_fingerprint": "b" * 64,
    }
    replay = await persistence.create_or_get_agent_run(**common)
    actor_conflict = await persistence.create_or_get_agent_run(**common)
    fingerprint_conflict = await persistence.create_or_get_agent_run(**common)
    assert replay.outcome == AgentRunCreateOutcome.REPLAYED
    assert replay.run_id is not None
    assert actor_conflict.outcome == AgentRunCreateOutcome.ACTOR_CONFLICT
    assert actor_conflict.run_id is None
    assert fingerprint_conflict.outcome == AgentRunCreateOutcome.CONFLICT
    assert fingerprint_conflict.run_id is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fingerprint", "version", "message"),
    [
        ("short", 1, "SHA-256"),
        ("g" * 64, 1, "lowercase hexadecimal"),
        ("a" * 64, True, "version"),
        ("a" * 64, 0, "version"),
    ],
)
async def test_create_or_get_agent_run_validates_fingerprint_before_rpc(
    fingerprint, version, message
):
    client = SupabaseRestClient(
        project_url="https://project.supabase.co", secret_key="test-secret"
    )
    with pytest.raises(ValueError, match=message):
        await SupabaseExecutionPersistence(client).create_or_get_agent_run(
            organization_id=uuid4(),
            actor_id=uuid4(),
            request_id=uuid4(),
            request_fingerprint=fingerprint,
            fingerprint_version=version,
        )


@pytest.mark.asyncio
async def test_finish_agent_run_calls_atomic_completion_rpc():
    organization_id, run_id, lease_token = uuid4(), uuid4(), uuid4()

    def handler(request):
        assert request.url.path.endswith("/rpc/finish_agent_run")
        import json as json_module
        body = json_module.loads(request.read())
        assert body == {
            "p_organization_id": str(organization_id),
            "p_run_id": str(run_id),
            "p_worker_id": "agent-worker-1",
            "p_lease_token": str(lease_token),
            "p_status": "failed",
            "p_error_code": "TOOL_TIMEOUT",
        }
        return httpx.Response(200, json=True)

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    result = await SupabaseExecutionPersistence(client).finish_agent_run(
        organization_id=organization_id,
        run_id=run_id,
        worker_id=" agent-worker-1 ",
        lease_token=lease_token,
        status="failed",
        error_code="TOOL_TIMEOUT",
    )
    assert result is True


@pytest.mark.asyncio
async def test_finish_agent_run_rejects_nonterminal_or_malformed_completion():
    persistence = SupabaseExecutionPersistence(
        SupabaseRestClient(project_url="https://project.supabase.co", secret_key="test-secret")
    )
    common = {
        "organization_id": uuid4(),
        "run_id": uuid4(),
        "worker_id": "worker-1",
        "lease_token": uuid4(),
    }
    with pytest.raises(ValueError, match="terminal"):
        await persistence.finish_agent_run(**common, status="running")
    with pytest.raises(ValueError, match="require an error code"):
        await persistence.finish_agent_run(**common, status="failed")
    with pytest.raises(ValueError, match="cannot include"):
        await persistence.finish_agent_run(
            **common, status="succeeded", error_code="UNEXPECTED"
        )
