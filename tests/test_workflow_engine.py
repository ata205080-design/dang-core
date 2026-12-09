from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from dang.workflows.engine import WorkflowAdmissionError, WorkflowEngine
from dang.workflows.persistence import WorkflowStepLease


def definition_payload():
    return {
        "schema_version": 1,
        "workflow_key": "orders.follow_up",
        "display_name": "Orders follow up",
        "trigger": "manual",
        "risk_level": "low",
        "required_roles": ["owner", "admin"],
        "nodes": [
            {"node_id": "start", "kind": "transform", "config": {"mapping": {"state": "new"}}},
            {
                "node_id": "finish",
                "kind": "terminal",
                "depends_on": ["start"],
                "config": {"outcome": "success"},
            },
        ],
    }


class WorkflowRepositoryFake:
    def __init__(self):
        self.definition_calls = []
        self.run_calls = []
        self.claim_calls = []
        self.complete_calls = []
        self.cancel_calls = []
        self.recovery_calls = []

    async def create_definition_version(self, **kwargs):
        self.definition_calls.append(kwargs)
        return uuid4()

    async def create_run(self, **kwargs):
        self.run_calls.append(kwargs)
        return uuid4()

    async def claim_step(self, **kwargs):
        self.claim_calls.append(kwargs)
        return WorkflowStepLease(
            lease_generation=1,
            attempt=1,
            lease_expires_at=datetime.now(UTC) + timedelta(seconds=60),
        )

    async def complete_step(self, **kwargs):
        self.complete_calls.append(kwargs)
        return kwargs["status"]

    async def reconcile_expired_steps(self, **kwargs):
        from dang.workflows.persistence import WorkflowRecoveryReport
        self.recovery_calls.append(kwargs)
        return WorkflowRecoveryReport(1, 0, 0)

    async def cancel_run(self, **kwargs):
        self.cancel_calls.append(kwargs)
        return True


@pytest.mark.asyncio
async def test_publish_definition_validates_registry_key_and_sends_canonical_digest():
    repository = WorkflowRepositoryFake()
    engine = WorkflowEngine(repository)
    organization_id = uuid4()
    registry_id = uuid4()
    actor_id = uuid4()

    definition_id, definition = await engine.publish_definition(
        organization_id=organization_id,
        workflow_registry_id=registry_id,
        expected_workflow_key="orders.follow_up",
        version=1,
        actor_user_id=actor_id,
        payload=definition_payload(),
    )

    assert isinstance(definition_id, type(uuid4()))
    assert definition.definition_digest() == repository.definition_calls[0]["definition_digest"]
    assert repository.definition_calls[0]["organization_id"] == organization_id


@pytest.mark.asyncio
async def test_publish_definition_rejects_registry_key_mismatch_before_persistence():
    repository = WorkflowRepositoryFake()
    engine = WorkflowEngine(repository)

    with pytest.raises(WorkflowAdmissionError, match="REGISTRY_KEY_MISMATCH"):
        await engine.publish_definition(
            organization_id=uuid4(),
            workflow_registry_id=uuid4(),
            expected_workflow_key="different.workflow",
            version=1,
            actor_user_id=uuid4(),
            payload=definition_payload(),
        )
    assert repository.definition_calls == []


@pytest.mark.asyncio
async def test_manual_run_requires_actor_and_uses_hashed_idempotency_context():
    repository = WorkflowRepositoryFake()
    engine = WorkflowEngine(repository)
    ids = {
        "organization_id": uuid4(),
        "workflow_registry_id": uuid4(),
        "definition_version_id": uuid4(),
    }

    with pytest.raises(WorkflowAdmissionError, match="ACTOR_REQUIRED"):
        await engine.start_run(
            **ids,
            trigger_kind="manual",
            trigger_ref="manual:one",
            actor_user_id=None,
            idempotency_key="same-key",
        )

    await engine.start_run(
        **ids,
        trigger_kind="manual",
        trigger_ref="manual:one",
        actor_user_id=uuid4(),
        idempotency_key="same-key",
        trigger_context_digest="a" * 64,
    )
    call = repository.run_calls[0]
    assert call["idempotency_key_hash"] != "same-key"
    assert len(call["idempotency_key_hash"]) == 64
    assert len(call["trigger_fingerprint"]) == 64


@pytest.mark.asyncio
async def test_run_fingerprint_is_deterministic_for_same_trusted_context():
    repository = WorkflowRepositoryFake()
    engine = WorkflowEngine(repository)
    ids = {
        "organization_id": uuid4(),
        "workflow_registry_id": uuid4(),
        "definition_version_id": uuid4(),
    }
    context = {
        **ids,
        "trigger_kind": "event",
        "trigger_ref": "internal:orders:42",
        "actor_user_id": None,
        "idempotency_key": "event-42",
        "trigger_context_digest": "b" * 64,
    }

    await engine.start_run(**context)
    await engine.start_run(**context)

    assert repository.run_calls[0]["idempotency_key_hash"] == repository.run_calls[1]["idempotency_key_hash"]
    assert repository.run_calls[0]["trigger_fingerprint"] == repository.run_calls[1]["trigger_fingerprint"]
    assert repository.run_calls[0]["trigger_context_digest"] == "b" * 64


@pytest.mark.asyncio
async def test_claim_and_completion_validate_fenced_lease_contract():
    repository = WorkflowRepositoryFake()
    engine = WorkflowEngine(repository)
    ids = {
        "organization_id": uuid4(),
        "workflow_run_id": uuid4(),
        "node_id": "step_one",
        "lease_token": uuid4(),
    }

    lease = await engine.claim_step(**ids)
    assert lease.lease_generation == 1
    assert lease.attempt == 1

    with pytest.raises(WorkflowAdmissionError, match="ERROR_CODE_REQUIRED"):
        await engine.complete_step(
            **ids,
            lease_generation=lease.lease_generation,
            status="failed",
        )

    assert await engine.complete_step(
        **ids,
        lease_generation=lease.lease_generation,
        status="completed",
        output_digest="c" * 64,
        output_ref="workflow-output:run/step_one",
    ) == "completed"
    assert repository.complete_calls[0]["output_ref"] == "workflow-output:run/step_one"


@pytest.mark.asyncio
async def test_cancel_run_delegates_to_transactional_rpc_boundary():
    repository = WorkflowRepositoryFake()
    engine = WorkflowEngine(repository)
    ids = {
        "organization_id": uuid4(),
        "workflow_run_id": uuid4(),
        "actor_user_id": uuid4(),
    }

    assert await engine.cancel_run(**ids) is True
    assert repository.cancel_calls == [ids]



@pytest.mark.asyncio
async def test_publish_definition_rejects_mismatched_version_before_persistence():
    repository = WorkflowRepositoryFake()
    engine = WorkflowEngine(repository)
    payload = definition_payload()
    payload["version"] = 2

    with pytest.raises(WorkflowAdmissionError, match="WORKFLOW_VERSION_MISMATCH"):
        await engine.publish_definition(
            organization_id=uuid4(),
            workflow_registry_id=uuid4(),
            expected_workflow_key="orders.follow_up",
            version=1,
            actor_user_id=uuid4(),
            payload=payload,
        )
    assert repository.definition_calls == []


@pytest.mark.asyncio
async def test_idempotency_hash_is_scoped_to_tenant_workflow_and_actor():
    repository = WorkflowRepositoryFake()
    engine = WorkflowEngine(repository)
    organization_id = uuid4()
    first_workflow = uuid4()
    second_workflow = uuid4()
    actor_id = uuid4()
    version_id = uuid4()

    for workflow_registry_id in (first_workflow, second_workflow):
        await engine.start_run(
            organization_id=organization_id,
            workflow_registry_id=workflow_registry_id,
            definition_version_id=version_id,
            trigger_kind="manual",
            trigger_ref="manual:scope-test",
            actor_user_id=actor_id,
            idempotency_key="shared-client-key",
        )

    assert (
        repository.run_calls[0]["idempotency_key_hash"]
        != repository.run_calls[1]["idempotency_key_hash"]
    )


@pytest.mark.asyncio
async def test_event_run_requires_payload_digest():
    repository = WorkflowRepositoryFake()
    engine = WorkflowEngine(repository)

    with pytest.raises(WorkflowAdmissionError, match="CONTEXT_DIGEST_REQUIRED"):
        await engine.start_run(
            organization_id=uuid4(),
            workflow_registry_id=uuid4(),
            definition_version_id=uuid4(),
            trigger_kind="event",
            trigger_ref="internal:orders:43",
            actor_user_id=None,
            idempotency_key="event-43",
        )
    assert repository.run_calls == []


@pytest.mark.asyncio
async def test_claim_rejects_boolean_lease_duration_before_repository():
    repository = WorkflowRepositoryFake()
    engine = WorkflowEngine(repository)

    with pytest.raises(WorkflowAdmissionError, match="LEASE_DURATION_INVALID"):
        await engine.claim_step(
            organization_id=uuid4(),
            workflow_run_id=uuid4(),
            node_id="step_one",
            lease_token=uuid4(),
            lease_seconds=True,
        )
    assert repository.claim_calls == []


@pytest.mark.asyncio
async def test_complete_rejects_boolean_lease_generation():
    repository = WorkflowRepositoryFake()
    engine = WorkflowEngine(repository)

    with pytest.raises(WorkflowAdmissionError, match="LEASE_GENERATION_INVALID"):
        await engine.complete_step(
            organization_id=uuid4(),
            workflow_run_id=uuid4(),
            node_id="step_one",
            lease_token=uuid4(),
            lease_generation=True,
            status="completed",
        )
    assert repository.complete_calls == []


@pytest.mark.asyncio
async def test_publish_definition_rejects_invalid_tenant_identity():
    repository = WorkflowRepositoryFake()
    engine = WorkflowEngine(repository)

    with pytest.raises(WorkflowAdmissionError, match="ORGANIZATION_ID_INVALID"):
        await engine.publish_definition(
            organization_id="not-a-uuid",
            workflow_registry_id=uuid4(),
            expected_workflow_key="orders.follow_up",
            version=1,
            actor_user_id=uuid4(),
            payload=definition_payload(),
        )
    assert repository.definition_calls == []


@pytest.mark.asyncio
async def test_engine_recovery_uses_bounded_policy_and_validates_limits():
    repository = WorkflowRepositoryFake()
    engine = WorkflowEngine(repository)

    report = await engine.reconcile_expired_steps(limit=12, max_attempts=4)

    assert report.retried_steps == 1
    assert repository.recovery_calls == [{"limit": 12, "max_attempts": 4}]
    with pytest.raises(WorkflowAdmissionError, match="RECOVERY_ATTEMPTS_INVALID"):
        await engine.reconcile_expired_steps(max_attempts=0)
    assert len(repository.recovery_calls) == 1
