from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from dang.core.durable_recovery import (
    DurableHarnessRecoveryHandler,
    DurableRecoveryOutcome,
)
from dang.core.durable_resume import DurableHarnessResumeCoordinator
from dang.core.durable_run import DurableRunCoordinator
from dang.core.harness import HarnessSnapshot, HarnessState
from dang.core.harness_persistence import SupabaseHarnessCheckpointStore
from dang.planner.planner import ExecutionPlan, PlannedStep
from dang.tools.recovery import ExternalExecutionState, RunRecoveryCoordinator
from dang.tools.supabase_execution_persistence import (
    AgentRunCreateOutcome,
    AgentRunCreateResult,
    RunLease,
    RunLeaseOutcome,
)
from dang.tools.contracts import ExecutionStatus, RiskLevel, ToolDefinition, ToolExecutionResult


class RecoveryStoreFake:
    def __init__(
        self, *, run_id, steps=None, lease_outcome=RunLeaseOutcome.ACQUIRED,
        run_status="running",
    ):
        self.run_id = run_id
        self.run_status = run_status
        self.steps = list(steps or [])
        self.lease_outcome = lease_outcome
        self.lease_token = uuid4()
        self.releases = []
        self.accept_calls = []
        self.claim_calls = []

    async def create_or_get_agent_run(self, **kwargs):
        self.accept_calls.append(kwargs)
        return AgentRunCreateResult(
            AgentRunCreateOutcome.REPLAYED, self.run_id, self.run_status
        )

    async def claim_run(self, *, organization_id, run_id, worker_id, lease_seconds):
        self.claim_calls.append((organization_id, run_id, worker_id, lease_seconds))
        if self.lease_outcome == RunLeaseOutcome.BUSY:
            return RunLease(RunLeaseOutcome.BUSY, run_id)
        return RunLease(
            RunLeaseOutcome.ACQUIRED,
            run_id,
            self.lease_token,
            worker_id,
            datetime.now(UTC) + timedelta(seconds=lease_seconds),
        )

    async def release_run_lease(self, **kwargs):
        self.releases.append(kwargs)
        return True

    async def get_run_resume_state(self, *, organization_id, run_id):
        if run_id != self.run_id:
            return None
        return {"run_id": str(run_id), "steps": list(self.steps)}

    async def record_run_step(self, **kwargs):
        row = {
            "step_index": kwargs["step_index"],
            "step_type": kwargs["step_type"],
            "status": kwargs["status"],
            "input_snapshot": kwargs["input_snapshot"],
            "output_snapshot": kwargs["output_snapshot"],
        }
        if row["step_index"] == len(self.steps):
            self.steps.append(row)
        else:
            self.steps[row["step_index"]] = row
        return True


class ObserverFake:
    def __init__(self):
        self.calls = []

    async def get_execution_state(self, *, execution_target_ref, execution_id):
        self.calls.append((execution_target_ref, execution_id))
        return ExternalExecutionState(status="running")


def make_tool():
    return ToolDefinition(
        tool_id="inventory.read",
        version="1.0",
        description="Read inventory",
        organization_id=None,
        enabled=True,
        allowed_roles={"manager"},
        risk_level=RiskLevel.LOW,
        approval_required=False,
        execution_target_ref="local.inventory.read",
        input_schema={
            "type": "object",
            "properties": {"sku": {"type": "string"}},
            "required": ["sku"],
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {"quantity": {"type": "integer"}},
            "required": ["quantity"],
            "additionalProperties": False,
        },
    )


def make_plan():
    tool = make_tool()
    return ExecutionPlan(
        plan_id=uuid4(),
        goal="Read stock",
        steps=(
            PlannedStep(
                step_id="step_1",
                kind="tool",
                purpose="Read stock",
                arguments={"sku": "SKU-1"},
                depends_on=(),
                tool=tool,
                risk_level=RiskLevel.LOW,
                approval_required=False,
            ),
            PlannedStep(
                step_id="step_2",
                kind="respond",
                purpose="Summarize",
                arguments={},
                depends_on=("step_1",),
                tool=None,
                risk_level=RiskLevel.LOW,
                approval_required=False,
            ),
        ),
        final_response_instructions="Summarize the result",
    )


def make_handler(store, observer):
    run_coordinator = DurableRunCoordinator(store=store, worker_id="recovery-worker")
    checkpoint_store = SupabaseHarnessCheckpointStore(store)
    resume_coordinator = DurableHarnessResumeCoordinator(checkpoint_store)
    recovery_coordinator = RunRecoveryCoordinator(
        persistence=store, observer=observer
    )
    return DurableHarnessRecoveryHandler(
        run_coordinator=run_coordinator,
        recovery_coordinator=recovery_coordinator,
        resume_coordinator=resume_coordinator,
        persistence=store,
    ), resume_coordinator


@pytest.mark.asyncio
async def test_recovery_handler_admits_new_run_for_planning_with_lease():
    run_id, org_id, actor_id, request_id = uuid4(), uuid4(), uuid4(), uuid4()
    store = RecoveryStoreFake(run_id=run_id)
    observer = ObserverFake()
    handler, _ = make_handler(store, observer)

    result = await handler.prepare(
        organization_id=org_id,
        actor_id=actor_id,
        request_id=request_id,
        user_request="Read stock",
        language="en",
        actor_role="manager",
        current_tools=[make_tool()],
    )

    assert result.outcome == DurableRecoveryOutcome.PLAN_REQUIRED
    assert result.lease is not None
    assert result.record.run_id == run_id
    assert store.releases == []
    assert observer.calls == []


@pytest.mark.asyncio
async def test_recovery_handler_restores_checkpoint_only_run():
    run_id, org_id, actor_id, request_id = uuid4(), uuid4(), uuid4(), uuid4()
    store = RecoveryStoreFake(run_id=run_id)
    observer = ObserverFake()
    handler, resume = make_handler(store, observer)
    snapshot = HarnessSnapshot(
        run_id=run_id,
        organization_id=org_id,
        actor_id=actor_id,
        request_id=request_id,
        state=HarnessState.RUNNING,
        version=2,
    )
    await resume.save(
        snapshot,
        plan=make_plan(),
        completed_results=(),
        current_step_id="step_1",
        lease_token=store.lease_token,
    )

    result = await handler.prepare(
        organization_id=org_id,
        actor_id=actor_id,
        request_id=request_id,
        user_request="Read stock",
        language="en",
        actor_role="manager",
        current_tools=[make_tool()],
    )

    assert result.outcome == DurableRecoveryOutcome.RESUMABLE
    assert result.restoration is not None
    assert result.restoration.plan.steps[0].step_id == "step_1"
    assert result.lease is not None


@pytest.mark.asyncio
async def test_recovery_handler_releases_lease_for_ambiguous_running_intent():
    run_id, org_id, actor_id, request_id = uuid4(), uuid4(), uuid4(), uuid4()
    store = RecoveryStoreFake(
        run_id=run_id,
        steps=[{
            "step_index": 0,
            "step_type": "harness.tool_intent.v1",
            "status": "running",
            "execution_target_ref": "api-inventory-v1",
            "idempotency_key": "a" * 64,
        }],
    )
    observer = ObserverFake()
    handler, _ = make_handler(store, observer)

    result = await handler.prepare(
        organization_id=org_id,
        actor_id=actor_id,
        request_id=request_id,
        user_request="Read stock",
        language="en",
        actor_role="manager",
        current_tools=[make_tool()],
    )

    assert result.outcome == DurableRecoveryOutcome.MANUAL_REVIEW
    assert result.lease is None
    assert len(store.releases) == 1
    assert observer.calls == []


@pytest.mark.asyncio
async def test_recovery_handler_releases_lease_for_waiting_approval():
    run_id, org_id, actor_id, request_id = uuid4(), uuid4(), uuid4(), uuid4()
    store = RecoveryStoreFake(
        run_id=run_id,
        steps=[{
            "step_index": 0,
            "step_type": "tool_execution",
            "status": "awaiting_approval",
        }],
    )
    handler, _ = make_handler(store, ObserverFake())

    result = await handler.prepare(
        organization_id=org_id,
        actor_id=actor_id,
        request_id=request_id,
        user_request="Read stock",
        language="en",
        actor_role="manager",
        current_tools=[make_tool()],
    )

    assert result.outcome == DurableRecoveryOutcome.WAITING
    assert result.lease is None
    assert len(store.releases) == 1


@pytest.mark.asyncio
async def test_recovery_handler_does_not_inspect_or_dispatch_when_lease_is_busy():
    run_id, org_id, actor_id, request_id = uuid4(), uuid4(), uuid4(), uuid4()
    store = RecoveryStoreFake(
        run_id=run_id, lease_outcome=RunLeaseOutcome.BUSY
    )
    observer = ObserverFake()
    handler, _ = make_handler(store, observer)

    result = await handler.prepare(
        organization_id=org_id,
        actor_id=actor_id,
        request_id=request_id,
        user_request="Read stock",
        language="en",
        actor_role="manager",
        current_tools=[make_tool()],
    )

    assert result.outcome == DurableRecoveryOutcome.BUSY
    assert result.lease is None
    assert observer.calls == []
    assert store.releases == []


@pytest.mark.asyncio
async def test_recovery_handler_resumes_when_checkpoint_and_completed_journal_match():
    run_id, org_id, actor_id, request_id = uuid4(), uuid4(), uuid4(), uuid4()
    store = RecoveryStoreFake(run_id=run_id)
    observer = ObserverFake()
    handler, resume = make_handler(store, observer)
    plan = make_plan()
    result = ToolExecutionResult(
        request_id=request_id,
        status=ExecutionStatus.SUCCEEDED,
        result={"quantity": 5},
    )
    await store.record_run_step(
        organization_id=org_id,
        run_id=run_id,
        step_index=0,
        step_type="harness.tool_intent.v1",
        status="succeeded",
        input_snapshot={"step_id": "step_1", "tool_id": "inventory.read"},
        output_snapshot={"status": "succeeded"},
        tool_key="inventory.read",
        idempotency_key="d" * 64,
        lease_token=store.lease_token,
    )
    snapshot = HarnessSnapshot(
        run_id=run_id,
        organization_id=org_id,
        actor_id=actor_id,
        request_id=request_id,
        state=HarnessState.RUNNING,
        version=2,
    )
    await resume.save(
        snapshot,
        plan=plan,
        completed_results=(("step_1", result),),
        current_step_id="step_2",
        lease_token=store.lease_token,
    )

    recovered = await handler.prepare(
        organization_id=org_id,
        actor_id=actor_id,
        request_id=request_id,
        user_request="Read stock",
        language="en",
        actor_role="manager",
        current_tools=[make_tool()],
    )

    assert recovered.outcome == DurableRecoveryOutcome.RESUMABLE
    assert recovered.restoration is not None
    assert recovered.restoration.completed_results["step_1"].result == {"quantity": 5}


@pytest.mark.asyncio
async def test_recovery_handler_quarantines_successful_intent_missing_from_checkpoint():
    run_id, org_id, actor_id, request_id = uuid4(), uuid4(), uuid4(), uuid4()
    store = RecoveryStoreFake(run_id=run_id)
    observer = ObserverFake()
    handler, resume = make_handler(store, observer)
    plan = make_plan()
    snapshot = HarnessSnapshot(
        run_id=run_id,
        organization_id=org_id,
        actor_id=actor_id,
        request_id=request_id,
        state=HarnessState.RUNNING,
        version=2,
    )
    # Simulate the last committed checkpoint before the tool result was recorded.
    await resume.save(
        snapshot,
        plan=plan,
        completed_results=(),
        current_step_id="step_1",
        lease_token=store.lease_token,
    )
    await store.record_run_step(
        organization_id=org_id,
        run_id=run_id,
        step_index=1,
        step_type="harness.tool_intent.v1",
        status="succeeded",
        input_snapshot={"step_id": "step_1", "tool_id": "inventory.read"},
        output_snapshot={"status": "succeeded"},
        tool_key="inventory.read",
        idempotency_key="e" * 64,
        lease_token=store.lease_token,
    )

    recovered = await handler.prepare(
        organization_id=org_id,
        actor_id=actor_id,
        request_id=request_id,
        user_request="Read stock",
        language="en",
        actor_role="manager",
        current_tools=[make_tool()],
    )

    assert recovered.outcome == DurableRecoveryOutcome.MANUAL_REVIEW
    assert recovered.lease is None
    assert len(store.releases) == 1


@pytest.mark.asyncio
async def test_terminal_success_restores_final_plan_without_claiming_or_replaying_tools():
    run_id, org_id, actor_id, request_id = uuid4(), uuid4(), uuid4(), uuid4()
    store = RecoveryStoreFake(run_id=run_id, run_status="succeeded")
    handler, resume = make_handler(store, ObserverFake())
    plan = make_plan()
    result = ToolExecutionResult(
        request_id=request_id,
        status=ExecutionStatus.SUCCEEDED,
        result={"quantity": 3},
    )
    await store.record_run_step(
        organization_id=org_id,
        run_id=run_id,
        step_index=0,
        step_type="harness.tool_intent.v1",
        status="succeeded",
        input_snapshot={"step_id": "step_1", "tool_id": "inventory.read"},
        output_snapshot={"status": "succeeded"},
        tool_key="inventory.read",
        idempotency_key="f" * 64,
        lease_token=store.lease_token,
    )
    snapshot = HarnessSnapshot(
        run_id=run_id,
        organization_id=org_id,
        actor_id=actor_id,
        request_id=request_id,
        state=HarnessState.RUNNING,
        version=2,
    )
    await resume.save(
        snapshot,
        plan=plan,
        completed_results=(("step_1", result),),
        current_step_id="step_2",
        lease_token=store.lease_token,
    )

    recovered = await handler.prepare(
        organization_id=org_id,
        actor_id=actor_id,
        request_id=request_id,
        user_request="Read stock",
        language="en",
        actor_role="manager",
        current_tools=[make_tool()],
    )

    assert recovered.outcome == DurableRecoveryOutcome.TERMINAL
    assert recovered.restoration is not None
    assert recovered.restoration.completed_results["step_1"].result == {"quantity": 3}
    assert store.claim_calls == []


@pytest.mark.asyncio
async def test_terminal_success_without_aligned_checkpoint_requires_manual_review():
    run_id, org_id, actor_id, request_id = uuid4(), uuid4(), uuid4(), uuid4()
    store = RecoveryStoreFake(run_id=run_id, run_status="succeeded")
    handler, _ = make_handler(store, ObserverFake())

    recovered = await handler.prepare(
        organization_id=org_id,
        actor_id=actor_id,
        request_id=request_id,
        user_request="Read stock",
        language="en",
        actor_role="manager",
        current_tools=[make_tool()],
    )

    assert recovered.outcome == DurableRecoveryOutcome.MANUAL_REVIEW
    assert recovered.restoration is None
    assert store.claim_calls == []
