from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from dang.workflows.persistence import (
    SupabaseWorkflowRepository,
    WorkflowPersistenceError,
    WorkflowStepLease,
    WorkflowRecoveryReport,
)


class RpcClientFake:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    async def rpc(self, function_name, payload):
        self.calls.append((function_name, payload))
        return self.responses[function_name]


@pytest.mark.asyncio
async def test_create_definition_version_uses_the_validated_rpc_contract():
    definition_id = uuid4()
    client = RpcClientFake({"create_workflow_definition_version": str(definition_id)})
    repository = SupabaseWorkflowRepository(client)
    organization_id, registry_id, actor_id = uuid4(), uuid4(), uuid4()

    result = await repository.create_definition_version(
        organization_id=organization_id,
        workflow_registry_id=registry_id,
        version=3,
        definition={"schema_version": 1, "version": 3},
        definition_digest="a" * 64,
        actor_user_id=actor_id,
    )

    assert result == definition_id
    name, payload = client.calls[0]
    assert name == "create_workflow_definition_version"
    assert payload["p_organization_id"] == str(organization_id)
    assert payload["p_version"] == 3
    assert payload["p_definition_digest"] == "a" * 64


@pytest.mark.asyncio
async def test_create_run_sends_only_hashed_idempotency_and_trigger_fingerprints():
    run_id = uuid4()
    client = RpcClientFake({"create_workflow_run": str(run_id)})
    repository = SupabaseWorkflowRepository(client)

    result = await repository.create_run(
        organization_id=uuid4(),
        workflow_registry_id=uuid4(),
        definition_version_id=uuid4(),
        trigger_kind="event",
        trigger_ref="internal:orders:42",
        actor_user_id=None,
        idempotency_key_hash="b" * 64,
        trigger_fingerprint="c" * 64,
        trigger_context_digest="f" * 64,
    )

    assert result == run_id
    name, payload = client.calls[0]
    assert name == "create_workflow_run"
    assert payload["p_actor_user_id"] is None
    assert payload["p_idempotency_key_hash"] == "b" * 64
    assert payload["p_trigger_context_digest"] == "f" * 64
    assert "idempotency_key" not in payload


@pytest.mark.asyncio
async def test_claim_step_parses_timezone_aware_fenced_lease():
    expiry = datetime(2030, 1, 1, tzinfo=UTC)
    client = RpcClientFake({
        "claim_workflow_step": [{
            "lease_generation": 4,
            "attempt": 2,
            "lease_expires_at": expiry.isoformat(),
        }]
    })
    repository = SupabaseWorkflowRepository(client)

    lease = await repository.claim_step(
        organization_id=uuid4(),
        workflow_run_id=uuid4(),
        node_id="step_one",
        lease_token=uuid4(),
        lease_seconds=90,
    )

    assert lease == WorkflowStepLease(4, 2, expiry)


@pytest.mark.asyncio
async def test_claim_step_rejects_boolean_fencing_counters():
    client = RpcClientFake({
        "claim_workflow_step": [{
            "lease_generation": True,
            "attempt": 1,
            "lease_expires_at": "2030-01-01T00:00:00+00:00",
        }]
    })
    repository = SupabaseWorkflowRepository(client)

    with pytest.raises(WorkflowPersistenceError, match="malformed lease"):
        await repository.claim_step(
            organization_id=uuid4(),
            workflow_run_id=uuid4(),
            node_id="step_one",
            lease_token=uuid4(),
        )


@pytest.mark.asyncio
async def test_complete_and_cancel_preserve_rpc_results():
    client = RpcClientFake({
        "complete_workflow_step": "completed",
        "cancel_workflow_run": True,
        "release_due_workflow_waits": 0,
    })
    repository = SupabaseWorkflowRepository(client)
    organization_id, run_id, token, actor_id = uuid4(), uuid4(), uuid4(), uuid4()

    state = await repository.complete_step(
        organization_id=organization_id,
        workflow_run_id=run_id,
        node_id="step_one",
        lease_token=token,
        lease_generation=2,
        status="completed",
        output_digest="d" * 64,
        output_ref="workflow-output:run/step_one",
    )
    released = await repository.release_due_waits(limit=12)
    cancelled = await repository.cancel_run(
        organization_id=organization_id,
        workflow_run_id=run_id,
        actor_user_id=actor_id,
    )

    assert state == "completed"
    assert released == 0
    assert cancelled is True
    assert [call[0] for call in client.calls] == [
        "complete_workflow_step",
        "release_due_workflow_waits",
        "cancel_workflow_run",
    ]


@pytest.mark.asyncio
async def test_repository_rejects_malformed_identifiers_and_digests_before_rpc():
    client = RpcClientFake({})
    repository = SupabaseWorkflowRepository(client)

    with pytest.raises(ValueError, match="SHA-256"):
        await repository.create_run(
            organization_id=uuid4(),
            workflow_registry_id=uuid4(),
            definition_version_id=uuid4(),
            trigger_kind="manual",
            trigger_ref=None,
            actor_user_id=uuid4(),
            idempotency_key_hash="not-a-digest",
            trigger_fingerprint="e" * 64,
            trigger_context_digest=None,
        )
    assert client.calls == []


@pytest.mark.asyncio
async def test_repository_rejects_non_string_rpc_inputs_without_type_errors():
    client = RpcClientFake({})
    repository = SupabaseWorkflowRepository(client)

    with pytest.raises(ValueError, match="trigger_kind"):
        await repository.create_run(
            organization_id=uuid4(),
            workflow_registry_id=uuid4(),
            definition_version_id=uuid4(),
            trigger_kind=None,
            trigger_ref=None,
            actor_user_id=uuid4(),
            idempotency_key_hash="a" * 64,
            trigger_fingerprint="b" * 64,
        )

    with pytest.raises(ValueError, match="definition and SHA-256"):
        await repository.create_definition_version(
            organization_id=uuid4(),
            workflow_registry_id=uuid4(),
            version=1,
            definition={"schema_version": 1},
            definition_digest=None,
            actor_user_id=uuid4(),
        )

    with pytest.raises(ValueError, match="step status"):
        await repository.complete_step(
            organization_id=uuid4(),
            workflow_run_id=uuid4(),
            node_id="step_one",
            lease_token=uuid4(),
            lease_generation=1,
            status=[],
        )
    assert client.calls == []


@pytest.mark.asyncio
async def test_complete_step_unwraps_context_aware_rpc_object_response():
    client = RpcClientFake({
        "complete_workflow_step": {
            "complete_workflow_step": "running"
        }
    })
    repository = SupabaseWorkflowRepository(client)

    result = await repository.complete_step(
        organization_id=uuid4(),
        workflow_run_id=uuid4(),
        node_id="step_one",
        lease_token=uuid4(),
        lease_generation=1,
        status="completed",
    )

    assert result == "running"


@pytest.mark.asyncio
async def test_complete_wait_step_persists_timezone_aware_resume_at():
    client = RpcClientFake({"complete_workflow_step": "waiting"})
    repository = SupabaseWorkflowRepository(client)
    resume_at = datetime.now(UTC)

    result = await repository.complete_step(
        organization_id=uuid4(),
        workflow_run_id=uuid4(),
        node_id="wait_step",
        lease_token=uuid4(),
        lease_generation=1,
        status="waiting",
        resume_at=resume_at,
    )

    assert result == "waiting"
    assert client.calls[0][1]["p_resume_at"] == resume_at.isoformat()


@pytest.mark.asyncio
async def test_release_due_waits_rejects_unbounded_batch_size():
    client = RpcClientFake({})
    repository = SupabaseWorkflowRepository(client)

    with pytest.raises(ValueError, match="between 1 and 500"):
        await repository.release_due_waits(limit=501)
    assert client.calls == []


@pytest.mark.asyncio
async def test_reconcile_expired_steps_returns_bounded_recovery_report():
    client = RpcClientFake({
        "reconcile_expired_workflow_steps": [{
            "retried_steps": 2,
            "failed_steps": 1,
            "quarantined_runs": 3,
        }]
    })
    repository = SupabaseWorkflowRepository(client)

    report = await repository.reconcile_expired_steps(limit=8, max_attempts=4)

    assert report == WorkflowRecoveryReport(2, 1, 3)
    assert client.calls == [("reconcile_expired_workflow_steps", {
        "p_limit": 8,
        "p_max_attempts": 4,
    })]


@pytest.mark.asyncio
async def test_reconcile_expired_steps_rejects_malformed_counts_and_limits():
    client = RpcClientFake({
        "reconcile_expired_workflow_steps": [{
            "retried_steps": True,
            "failed_steps": 0,
            "quarantined_runs": 0,
        }]
    })
    repository = SupabaseWorkflowRepository(client)

    with pytest.raises(WorkflowPersistenceError, match="invalid counters"):
        await repository.reconcile_expired_steps()
    with pytest.raises(ValueError, match="max_attempts"):
        await repository.reconcile_expired_steps(max_attempts=11)
    assert len(client.calls) == 1
