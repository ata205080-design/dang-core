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
        assert body["p_external_execution_id"] == "provider-execution-42"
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
        external_execution_id="provider-execution-42",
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
async def test_create_or_get_run_calls_actor_bound_atomic_rpc():
    import json

    organization_id, actor_id, request_id = uuid4(), uuid4(), uuid4()
    fingerprint = "sha256:v1:" + "a" * 64
    expected_run_id = uuid4()

    def handler(request):
        assert request.url.path.endswith("/rpc/create_or_get_agent_run")
        body = json.loads(request.read())
        assert body == {
            "p_organization_id": str(organization_id),
            "p_actor_id": str(actor_id),
            "p_request_id": str(request_id),
            "p_request_fingerprint": fingerprint,
        }
        return httpx.Response(200, json={
            "outcome": "created",
            "run_id": str(expected_run_id),
            "organization_id": str(organization_id),
            "actor_id": str(actor_id),
            "request_id": str(request_id),
            "request_fingerprint": fingerprint,
            "status": "queued",
        })

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    result = await SupabaseExecutionPersistence(client).create_or_get_run(
        organization_id=organization_id,
        actor_id=actor_id,
        request_id=request_id,
        request_fingerprint=fingerprint,
    )
    assert result["outcome"] == "created"
    assert result["run_id"] == str(expected_run_id)


@pytest.mark.asyncio
async def test_create_or_get_run_rejects_malformed_rpc_identity():
    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"outcome": "created"})
        ),
    )
    with pytest.raises(ValueError, match="omitted required identity"):
        await SupabaseExecutionPersistence(client).create_or_get_run(
            organization_id=uuid4(),
            actor_id=uuid4(),
            request_id=uuid4(),
            request_fingerprint="sha256:v1:" + "b" * 64,
        )


@pytest.mark.asyncio
async def test_create_or_get_run_rejects_invalid_fingerprint_before_rpc():
    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
    )
    with pytest.raises(ValueError, match="versioned SHA-256"):
        await SupabaseExecutionPersistence(client).create_or_get_run(
            organization_id=uuid4(),
            actor_id=uuid4(),
            request_id=uuid4(),
            request_fingerprint="a" * 64,
        )


@pytest.mark.asyncio
async def test_complete_run_calls_fenced_terminal_rpc_and_checks_boolean():
    import json

    organization_id, run_id, lease_token = uuid4(), uuid4(), uuid4()

    def handler(request):
        assert request.url.path.endswith("/rpc/complete_agent_run")
        payload = json.loads(request.read())
        assert payload == {
            "p_organization_id": str(organization_id),
            "p_run_id": str(run_id),
            "p_worker_id": "worker-1",
            "p_lease_token": str(lease_token),
            "p_status": "succeeded",
            "p_error_code": None,
            "p_result_summary": "Completed safely",
        }
        return httpx.Response(200, json=True)

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    completed = await SupabaseExecutionPersistence(client).complete_run(
        organization_id=organization_id,
        run_id=run_id,
        worker_id=" worker-1 ",
        lease_token=lease_token,
        status="succeeded",
        result_summary="Completed safely",
    )
    assert completed is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"status": "running"}, "succeeded, failed, blocked, or cancelled"),
        ({"status": "blocked", "error_code": None}, "requires an error code"),
        ({"status": "succeeded", "error_code": "BAD"}, "cannot include an error code"),
        ({"worker_id": " "}, "Worker ID"),
        ({"lease_token": "not-a-uuid"}, "UUID fencing token"),
        ({"result_summary": "x" * 4001}, "4000 characters"),
    ],
)
async def test_complete_run_rejects_invalid_completion_before_rpc(overrides, message):
    arguments = {
        "organization_id": uuid4(),
        "run_id": uuid4(),
        "worker_id": "worker-1",
        "lease_token": uuid4(),
        "status": "failed",
        "error_code": "TOOL_FAILED",
        "result_summary": None,
    }
    arguments.update(overrides)
    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
    )
    expected_error = TypeError if "UUID fencing token" in message else ValueError
    with pytest.raises(expected_error, match=message):
        await SupabaseExecutionPersistence(client).complete_run(**arguments)


@pytest.mark.asyncio
async def test_complete_run_rejects_non_boolean_rpc_response():
    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"completed": True})
        ),
    )
    with pytest.raises(TypeError, match="non-boolean"):
        await SupabaseExecutionPersistence(client).complete_run(
            organization_id=uuid4(),
            run_id=uuid4(),
            worker_id="worker-1",
            lease_token=uuid4(),
            status="failed",
            error_code="TOOL_FAILED",
        )


@pytest.mark.asyncio
async def test_renew_run_lease_preserves_fencing_token_and_worker_identity():
    organization_id, run_id, lease_token = uuid4(), uuid4(), uuid4()
    expiry = datetime.now(UTC) + timedelta(seconds=90)

    def handler(request):
        import json as json_module
        assert request.url.path.endswith("/rpc/renew_agent_run_lease")
        payload = json_module.loads(request.read())
        assert payload == {
            "p_organization_id": str(organization_id),
            "p_run_id": str(run_id),
            "p_worker_id": "worker-1",
            "p_lease_token": str(lease_token),
            "p_lease_seconds": 90,
        }
        return httpx.Response(200, json={
            "outcome": "acquired",
            "lease_token": str(lease_token),
            "worker_id": "worker-1",
            "expires_at": expiry.isoformat(),
        })

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    renewed = await SupabaseExecutionPersistence(client).renew_run_lease(
        organization_id=organization_id,
        run_id=run_id,
        worker_id="worker-1",
        lease_token=lease_token,
        lease_seconds=90,
    )
    assert renewed.outcome == RunLeaseOutcome.ACQUIRED
    assert renewed.lease_token == lease_token
    assert renewed.worker_id == "worker-1"
    assert renewed.expires_at == expiry


@pytest.mark.asyncio
async def test_renew_run_lease_lost_outcome_has_no_execution_token():
    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"outcome": "lost"})
        ),
    )
    renewed = await SupabaseExecutionPersistence(client).renew_run_lease(
        organization_id=uuid4(),
        run_id=uuid4(),
        worker_id="worker-1",
        lease_token=uuid4(),
    )
    assert renewed.outcome == RunLeaseOutcome.LOST
    assert renewed.lease_token is None


@pytest.mark.asyncio
async def test_release_run_lease_uses_exact_worker_and_fencing_token():
    organization_id, run_id, lease_token = uuid4(), uuid4(), uuid4()

    def handler(request):
        import json as json_module
        assert request.url.path.endswith("/rpc/release_agent_run_lease")
        assert json_module.loads(request.read()) == {
            "p_organization_id": str(organization_id),
            "p_run_id": str(run_id),
            "p_worker_id": "worker-1",
            "p_lease_token": str(lease_token),
        }
        return httpx.Response(200, json=True)

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    released = await SupabaseExecutionPersistence(client).release_run_lease(
        organization_id=organization_id,
        run_id=run_id,
        worker_id="worker-1",
        lease_token=lease_token,
    )

    assert released is True


@pytest.mark.asyncio
async def test_release_run_lease_rejects_non_boolean_rpc_response():
    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"released": True})
        ),
    )
    with pytest.raises(TypeError, match="non-boolean"):
        await SupabaseExecutionPersistence(client).release_run_lease(
            organization_id=uuid4(),
            run_id=uuid4(),
            worker_id="worker-1",
            lease_token=uuid4(),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "error_code"),
    [("blocked", "APPROVAL_REJECTED"), ("cancelled", "RUN_CANCELLED")],
)
async def test_complete_run_accepts_canonical_non_success_terminal_statuses(
    status, error_code
):
    import json

    organization_id, run_id, lease_token = uuid4(), uuid4(), uuid4()

    def handler(request):
        payload = json.loads(request.read())
        assert payload["p_status"] == status
        assert payload["p_error_code"] == error_code
        assert payload["p_organization_id"] == str(organization_id)
        assert payload["p_run_id"] == str(run_id)
        assert payload["p_lease_token"] == str(lease_token)
        return httpx.Response(200, json=True)

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    completed = await SupabaseExecutionPersistence(client).complete_run(
        organization_id=organization_id,
        run_id=run_id,
        worker_id="worker-1",
        lease_token=lease_token,
        status=status,
        error_code=error_code,
    )

    assert completed is True


@pytest.mark.asyncio
async def test_suspend_run_uses_atomic_tenant_actor_fenced_rpc():
    import json

    organization_id, run_id, actor_id, request_id, lease_token = (
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    )
    snapshot = {
        "run_id": str(run_id),
        "organization_id": str(organization_id),
        "actor_id": str(actor_id),
        "request_id": str(request_id),
        "state": "waiting_for_user",
        "version": 1,
        "checkpoint_version": 1,
    }

    def handler(request):
        assert request.url.path.endswith("/rpc/suspend_agent_run")
        payload = json.loads(request.read())
        assert payload == {
            "p_organization_id": str(organization_id),
            "p_run_id": str(run_id),
            "p_actor_id": str(actor_id),
            "p_request_id": str(request_id),
            "p_worker_id": "worker-1",
            "p_lease_token": str(lease_token),
            "p_state": "waiting_for_user",
            "p_checkpoint_version": 1,
            "p_snapshot": snapshot,
        }
        return httpx.Response(200, json=True)

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    suspended = await SupabaseExecutionPersistence(client).suspend_run(
        organization_id=organization_id,
        run_id=run_id,
        actor_id=actor_id,
        request_id=request_id,
        worker_id="worker-1",
        lease_token=lease_token,
        state="waiting_for_user",
        checkpoint_version=1,
        snapshot=snapshot,
    )

    assert suspended is True


@pytest.mark.asyncio
async def test_suspend_run_rejects_out_of_range_checkpoint_version_before_rpc():
    organization_id, run_id, actor_id, request_id, lease_token = (
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    )
    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(
            lambda request: pytest.fail("RPC must not run for invalid checkpoint version")
        ),
    )
    with pytest.raises(ValueError, match="PostgreSQL integer range"):
        await SupabaseExecutionPersistence(client).suspend_run(
            organization_id=organization_id,
            run_id=run_id,
            actor_id=actor_id,
            request_id=request_id,
            worker_id="worker-1",
            lease_token=lease_token,
            state="waiting_for_user",
            checkpoint_version=2147483648,
            snapshot={
                "run_id": str(run_id),
                "organization_id": str(organization_id),
                "actor_id": str(actor_id),
                "request_id": str(request_id),
                "state": "waiting_for_user",
                "version": 1,
                "checkpoint_version": 2147483648,
            },
        )


@pytest.mark.asyncio
async def test_suspend_run_rejects_out_of_range_snapshot_version_before_rpc():
    organization_id, run_id, actor_id, request_id, lease_token = (
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    )
    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(
            lambda request: pytest.fail("RPC must not run for invalid snapshot version")
        ),
    )
    with pytest.raises(ValueError, match="PostgreSQL integer range"):
        await SupabaseExecutionPersistence(client).suspend_run(
            organization_id=organization_id,
            run_id=run_id,
            actor_id=actor_id,
            request_id=request_id,
            worker_id="worker-1",
            lease_token=lease_token,
            state="waiting_for_user",
            checkpoint_version=1,
            snapshot={
                "run_id": str(run_id),
                "organization_id": str(organization_id),
                "actor_id": str(actor_id),
                "request_id": str(request_id),
                "state": "waiting_for_user",
                "version": 2147483648,
                "checkpoint_version": 1,
            },
        )


@pytest.mark.asyncio
async def test_suspend_run_rejects_snapshot_identity_mismatch_before_rpc():
    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(
            lambda request: pytest.fail("RPC must not be called for mismatched snapshot")
        ),
    )
    with pytest.raises(ValueError, match="identity does not match"):
        await SupabaseExecutionPersistence(client).suspend_run(
            organization_id=uuid4(),
            run_id=uuid4(),
            actor_id=uuid4(),
            request_id=uuid4(),
            worker_id="worker-1",
            lease_token=uuid4(),
            state="paused",
            checkpoint_version=1,
            snapshot={"state": "paused", "version": 1},
        )


@pytest.mark.asyncio
async def test_suspend_run_rejects_non_boolean_rpc_response():
    organization_id, run_id, actor_id, request_id = uuid4(), uuid4(), uuid4(), uuid4()
    snapshot = {
        "run_id": str(run_id),
        "organization_id": str(organization_id),
        "actor_id": str(actor_id),
        "request_id": str(request_id),
        "state": "paused",
        "version": 1,
        "checkpoint_version": 1,
    }
    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"suspended": True})
        ),
    )
    with pytest.raises(TypeError, match="non-boolean"):
        await SupabaseExecutionPersistence(client).suspend_run(
            organization_id=organization_id,
            run_id=run_id,
            actor_id=actor_id,
            request_id=request_id,
            worker_id="worker-1",
            lease_token=uuid4(),
            state="paused",
            checkpoint_version=1,
            snapshot=snapshot,
        )


@pytest.mark.asyncio
async def test_resume_run_uses_authenticated_identity_versions_and_idempotency():
    import json

    organization_id, run_id, actor_id, request_id = uuid4(), uuid4(), uuid4(), uuid4()
    observed = {}
    resumed_snapshot = {
        "run_id": str(run_id),
        "organization_id": str(organization_id),
        "actor_id": str(actor_id),
        "request_id": str(request_id),
        "state": "running",
        "version": 10,
        "checkpoint_version": 4,
    }

    def handler(request):
        assert request.url.path.endswith("/rpc/resume_agent_run")
        observed.update(json.loads(request.read()))
        return httpx.Response(
            200,
            json={
                "outcome": "acquired",
                "worker_id": "worker-1",
                "lease_token": str(uuid4()),
                "expires_at": (datetime.now(UTC) + timedelta(seconds=60)).isoformat(),
                "snapshot": resumed_snapshot,
            },
        )

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(handler),
    )
    lease = await SupabaseExecutionPersistence(client).resume_run(
        organization_id=organization_id,
        run_id=run_id,
        actor_id=actor_id,
        request_id=request_id,
        worker_id="worker-1",
        lease_seconds=60,
        expected_checkpoint_version=4,
        expected_snapshot_version=9,
        idempotency_key="resume-4",
    )

    assert lease.outcome == RunLeaseOutcome.ACQUIRED
    assert lease.checkpoint_snapshot == resumed_snapshot
    assert observed == {
        "p_organization_id": str(organization_id),
        "p_run_id": str(run_id),
        "p_actor_id": str(actor_id),
        "p_request_id": str(request_id),
        "p_worker_id": "worker-1",
        "p_lease_seconds": 60,
        "p_expected_checkpoint_version": 4,
        "p_expected_snapshot_version": 9,
        "p_idempotency_key": "resume-4",
    }


@pytest.mark.asyncio
async def test_resume_run_rejects_invalid_versions_and_idempotency_key_before_rpc():
    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="test-secret",
        transport=httpx.MockTransport(
            lambda request: pytest.fail("RPC must not run for invalid resume input")
        ),
    )
    persistence = SupabaseExecutionPersistence(client)
    common = {
        "organization_id": uuid4(),
        "run_id": uuid4(),
        "actor_id": uuid4(),
        "request_id": uuid4(),
        "worker_id": "worker-1",
        "lease_seconds": 60,
        "expected_checkpoint_version": 1,
        "expected_snapshot_version": 0,
        "idempotency_key": "resume-1",
    }
    for overrides in (
        {"expected_checkpoint_version": 0},
        {"expected_checkpoint_version": 2147483648},
        {"expected_snapshot_version": -1},
        {"expected_snapshot_version": 2147483647},
        {"idempotency_key": " "},
    ):
        with pytest.raises(ValueError):
            await persistence.resume_run(**{**common, **overrides})
