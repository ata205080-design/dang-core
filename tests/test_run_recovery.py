from uuid import uuid4

import pytest

from dang.tools.recovery import (
    ExternalExecutionState,
    RecoveryAction,
    RunRecoveryCoordinator,
)


class PersistenceFake:
    def __init__(self, steps):
        self.steps = steps

    async def get_run_resume_state(self, *, organization_id, run_id):
        return {"run_id": str(run_id), "steps": self.steps}


class ObserverFake:
    def __init__(self, state=None):
        self.state = state
        self.calls = []

    async def get_execution_state(self, *, execution_target_ref, execution_id):
        self.calls.append((execution_target_ref, execution_id))
        return self.state


def step(index, status, **extra):
    return {"step_index": index, "status": status, **extra}


@pytest.mark.asyncio
async def test_recovery_skips_completed_steps_and_selects_next_pending():
    coordinator = RunRecoveryCoordinator(
        persistence=PersistenceFake([step(0, "succeeded"), step(1, "pending")]),
        observer=ObserverFake(),
    )
    plan = await coordinator.inspect(organization_id=uuid4(), run_id=uuid4())
    assert plan.action == RecoveryAction.START_PENDING_STEP
    assert plan.next_step_index == 1


@pytest.mark.asyncio
async def test_recovery_never_bypasses_human_approval():
    coordinator = RunRecoveryCoordinator(
        persistence=PersistenceFake([step(0, "succeeded"), step(1, "awaiting_approval")]),
        observer=ObserverFake(),
    )
    plan = await coordinator.inspect(organization_id=uuid4(), run_id=uuid4())
    assert plan.action == RecoveryAction.WAIT_FOR_APPROVAL
    assert plan.next_step_index == 1


@pytest.mark.asyncio
async def test_running_step_without_external_reference_requires_manual_review():
    coordinator = RunRecoveryCoordinator(
        persistence=PersistenceFake([step(0, "running")]),
        observer=ObserverFake(),
    )
    plan = await coordinator.inspect(organization_id=uuid4(), run_id=uuid4())
    assert plan.action == RecoveryAction.MANUAL_REVIEW


@pytest.mark.asyncio
async def test_running_external_execution_is_observed_not_restarted():
    observer = ObserverFake(ExternalExecutionState(status="running"))
    coordinator = RunRecoveryCoordinator(
        persistence=PersistenceFake([
            step(0, "running", execution_target_ref="wf-123", external_execution_id="exec-123")
        ]),
        observer=observer,
    )
    plan = await coordinator.inspect(organization_id=uuid4(), run_id=uuid4())
    assert plan.action == RecoveryAction.WAIT_FOR_EXTERNAL_EXECUTION
    assert observer.calls == [("wf-123", "exec-123")]


@pytest.mark.asyncio
async def test_external_success_without_evidence_is_not_accepted():
    observer = ObserverFake(ExternalExecutionState(status="success"))
    coordinator = RunRecoveryCoordinator(
        persistence=PersistenceFake([
            step(0, "running", execution_target_ref="wf-123", external_execution_id="exec-123")
        ]),
        observer=observer,
    )
    plan = await coordinator.inspect(organization_id=uuid4(), run_id=uuid4())
    assert plan.action == RecoveryAction.MANUAL_REVIEW


@pytest.mark.asyncio
async def test_external_success_with_evidence_requires_verification_before_commit():
    observer = ObserverFake(
        ExternalExecutionState(
            status="success",
            result_available=True,
            evidence_reference="external://wf-123/executions/exec-123",
        )
    )
    coordinator = RunRecoveryCoordinator(
        persistence=PersistenceFake([
            step(0, "running", execution_target_ref="wf-123", external_execution_id="exec-123")
        ]),
        observer=observer,
    )
    plan = await coordinator.inspect(organization_id=uuid4(), run_id=uuid4())
    assert plan.action == RecoveryAction.VERIFY_EXTERNAL_RESULT


@pytest.mark.asyncio
async def test_failed_step_retry_is_blocked_until_atomic_claim_exists():
    coordinator = RunRecoveryCoordinator(
        persistence=PersistenceFake([
            step(0, "failed", idempotency_key="stable-idempotency-key")
        ]),
        observer=ObserverFake(),
    )
    plan = await coordinator.inspect(organization_id=uuid4(), run_id=uuid4())
    assert plan.action == RecoveryAction.RETRY_REQUIRES_ATOMIC_CLAIM


@pytest.mark.asyncio
async def test_recovery_rejects_missing_run():
    class MissingPersistence:
        async def get_run_resume_state(self, *, organization_id, run_id):
            return None

    coordinator = RunRecoveryCoordinator(
        persistence=MissingPersistence(),
        observer=ObserverFake(),
    )
    plan = await coordinator.inspect(organization_id=uuid4(), run_id=uuid4())
    assert plan.action == RecoveryAction.BLOCKED_INVALID_STATE


@pytest.mark.asyncio
async def test_recovery_treats_harness_checkpoints_as_metadata_not_plan_steps():
    coordinator = RunRecoveryCoordinator(
        persistence=PersistenceFake([
            {**step(0, "succeeded"), "step_type": "tool_execution"},
            {
                **step(1, "succeeded"),
                "step_type": "harness.checkpoint.v1",
                "output_snapshot": {"schema_version": 1},
            },
            {**step(2, "pending"), "step_type": "tool_execution"},
        ]),
        observer=ObserverFake(),
    )
    plan = await coordinator.inspect(organization_id=uuid4(), run_id=uuid4())
    assert plan.action == RecoveryAction.START_PENDING_STEP
    assert plan.next_step_index == 2


@pytest.mark.asyncio
async def test_recovery_next_step_index_remains_append_position_after_checkpoint():
    coordinator = RunRecoveryCoordinator(
        persistence=PersistenceFake([
            {**step(0, "succeeded"), "step_type": "tool_execution"},
            {
                **step(1, "succeeded"),
                "step_type": "harness.checkpoint.v1",
            },
        ]),
        observer=ObserverFake(),
    )
    plan = await coordinator.inspect(organization_id=uuid4(), run_id=uuid4())
    assert plan.action == RecoveryAction.CONTINUE_AFTER_COMPLETED
    assert plan.next_step_index == 2

@pytest.mark.asyncio
async def test_recovery_defers_when_only_harness_checkpoint_metadata_exists():
    coordinator = RunRecoveryCoordinator(
        persistence=PersistenceFake([
            {
                **step(0, "succeeded"),
                "step_type": "harness.checkpoint.v1",
                "output_snapshot": {"schema_version": 1},
            },
            {
                **step(1, "succeeded"),
                "step_type": "harness.checkpoint.v1",
                "output_snapshot": {"schema_version": 1},
            },
        ]),
        observer=ObserverFake(),
    )

    plan = await coordinator.inspect(organization_id=uuid4(), run_id=uuid4())

    assert plan.action == RecoveryAction.NO_STEPS
    assert plan.next_step_index is None
    assert "reconstruct" in plan.reason



@pytest.mark.asyncio
async def test_running_harness_tool_intent_without_external_id_requires_manual_review():
    observer = ObserverFake(ExternalExecutionState(status="success"))
    coordinator = RunRecoveryCoordinator(
        persistence=PersistenceFake([
            step(
                0,
                "running",
                step_type="harness.tool_intent.v1",
                execution_target_ref="api-inventory-v1",
                idempotency_key="a" * 64,
            )
        ]),
        observer=observer,
    )

    plan = await coordinator.inspect(organization_id=uuid4(), run_id=uuid4())

    assert plan.action == RecoveryAction.MANUAL_REVIEW
    assert "ambiguous" in plan.reason
    assert observer.calls == []


@pytest.mark.asyncio
async def test_completed_harness_tool_intent_is_not_replayed():
    coordinator = RunRecoveryCoordinator(
        persistence=PersistenceFake([
            step(
                0,
                "succeeded",
                step_type="harness.tool_intent.v1",
                execution_target_ref="api-inventory-v1",
                idempotency_key="b" * 64,
            ),
            step(
                1,
                "succeeded",
                step_type="harness.checkpoint.v1",
            ),
        ]),
        observer=ObserverFake(),
    )

    plan = await coordinator.inspect(organization_id=uuid4(), run_id=uuid4())

    assert plan.action == RecoveryAction.CONTINUE_AFTER_COMPLETED
    assert plan.next_step_index == 2


@pytest.mark.asyncio
async def test_failed_harness_tool_intent_requires_fresh_lease_and_idempotency_verification():
    coordinator = RunRecoveryCoordinator(
        persistence=PersistenceFake([
            step(
                0,
                "failed",
                step_type="harness.tool_intent.v1",
                idempotency_key="c" * 64,
            )
        ]),
        observer=ObserverFake(),
    )

    plan = await coordinator.inspect(organization_id=uuid4(), run_id=uuid4())

    assert plan.action == RecoveryAction.RETRY_REQUIRES_ATOMIC_CLAIM
    assert "provider idempotency verification" in plan.reason


@pytest.mark.asyncio
async def test_running_harness_intent_with_external_id_waits_without_replay():
    observer = ObserverFake(ExternalExecutionState(status="running"))
    coordinator = RunRecoveryCoordinator(
        persistence=PersistenceFake([
            step(
                0,
                "running",
                step_type="harness.tool_intent.v1",
                execution_target_ref="api-inventory-v1",
                external_execution_id="provider-execution-42",
                idempotency_key="d" * 64,
            )
        ]),
        observer=observer,
    )

    plan = await coordinator.inspect(organization_id=uuid4(), run_id=uuid4())

    assert plan.action == RecoveryAction.WAIT_FOR_EXTERNAL_EXECUTION
    assert observer.calls == [("api-inventory-v1", "provider-execution-42")]


@pytest.mark.asyncio
async def test_provider_success_without_result_evidence_is_not_marked_complete():
    observer = ObserverFake(
        ExternalExecutionState(status="success", result_available=False)
    )
    coordinator = RunRecoveryCoordinator(
        persistence=PersistenceFake([
            step(
                0,
                "running",
                step_type="harness.tool_intent.v1",
                execution_target_ref="mcp-inventory-v1",
                external_execution_id="mcp-execution-99",
            )
        ]),
        observer=observer,
    )

    plan = await coordinator.inspect(organization_id=uuid4(), run_id=uuid4())

    assert plan.action == RecoveryAction.MANUAL_REVIEW


@pytest.mark.asyncio
async def test_provider_success_with_evidence_requires_verification_before_completion():
    observer = ObserverFake(
        ExternalExecutionState(
            status="success",
            result_available=True,
            evidence_reference="provider://execution/42/result",
        )
    )
    coordinator = RunRecoveryCoordinator(
        persistence=PersistenceFake([
            step(
                0,
                "running",
                step_type="harness.tool_intent.v1",
                execution_target_ref="api-inventory-v1",
                external_execution_id="provider-execution-42",
            )
        ]),
        observer=observer,
    )

    plan = await coordinator.inspect(organization_id=uuid4(), run_id=uuid4())

    assert plan.action == RecoveryAction.VERIFY_EXTERNAL_RESULT
    assert plan.external_execution_id == "provider-execution-42"
