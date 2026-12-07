from dataclasses import replace
from uuid import uuid4

import pytest

from dang.core.durable_resume import (
    DurableHarnessResumeCoordinator,
    DurableHarnessResumeError,
)
from dang.core.harness import HarnessSnapshot, HarnessState
from dang.core.harness_persistence import SupabaseHarnessCheckpointStore
from dang.planner.planner import ExecutionPlan, PlannedStep
from dang.tools.contracts import (
    ExecutionStatus,
    RiskLevel,
    ToolDefinition,
    ToolExecutionResult,
)


class ResumePersistenceFake:
    def __init__(self, run_id):
        self.run_id = run_id
        self.steps = []

    async def get_run_resume_state(self, *, organization_id, run_id):
        if run_id != self.run_id:
            return None
        return {"run_id": str(run_id), "steps": list(self.steps)}

    async def record_run_step(self, **kwargs):
        self.steps.append({
            "step_index": kwargs["step_index"],
            "step_type": kwargs["step_type"],
            "status": kwargs["status"],
            "output_snapshot": kwargs["output_snapshot"],
            "input_snapshot": kwargs["input_snapshot"],
        })
        return True


def make_tool(version="1.0", roles=None):
    return ToolDefinition(
        tool_id="inventory.read",
        version=version,
        description="Read inventory",
        organization_id=None,
        enabled=True,
        allowed_roles={"manager"} if roles is None else roles,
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


def make_plan(tool):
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
                purpose="Summarize stock",
                arguments={},
                depends_on=("step_1",),
                tool=None,
                risk_level=RiskLevel.LOW,
                approval_required=False,
            ),
        ),
        final_response_instructions="Summarize the quantity",
    )


def make_snapshot(run_id, org_id, actor_id, request_id):
    return HarnessSnapshot(
        run_id=run_id,
        organization_id=org_id,
        actor_id=actor_id,
        request_id=request_id,
        state=HarnessState.RUNNING,
        version=2,
    )


@pytest.mark.asyncio
async def test_durable_resume_round_trip_revalidates_current_tool_catalog():
    run_id, org_id, actor_id, request_id = uuid4(), uuid4(), uuid4(), uuid4()
    lease_token = uuid4()
    tool = make_tool()
    plan = make_plan(tool)
    result = ToolExecutionResult(
        request_id=request_id,
        status=ExecutionStatus.SUCCEEDED,
        result={"quantity": 9},
    )
    persistence = ResumePersistenceFake(run_id)
    coordinator = DurableHarnessResumeCoordinator(
        SupabaseHarnessCheckpointStore(persistence)
    )

    saved = await coordinator.save(
        make_snapshot(run_id, org_id, actor_id, request_id),
        plan=plan,
        completed_results=(("step_1", result),),
        current_step_id="step_2",
        lease_token=lease_token,
    )
    restored = await coordinator.restore(
        organization_id=org_id,
        actor_id=actor_id,
        request_id=request_id,
        run_id=run_id,
        actor_role="manager",
        current_tools=[tool],
    )

    assert saved.plan_id == plan.plan_id
    assert restored is not None
    assert restored.plan.plan_id == plan.plan_id
    assert restored.completed_results["step_1"].result == {"quantity": 9}


@pytest.mark.asyncio
async def test_durable_resume_rejects_tool_version_drift_and_actor_mismatch():
    run_id, org_id, actor_id = uuid4(), uuid4(), uuid4()
    tool = make_tool()
    plan = make_plan(tool)
    persistence = ResumePersistenceFake(run_id)
    coordinator = DurableHarnessResumeCoordinator(
        SupabaseHarnessCheckpointStore(persistence)
    )
    await coordinator.save(
        make_snapshot(run_id, org_id, actor_id, run_id),
        plan=plan,
        completed_results=(),
        current_step_id="step_1",
        lease_token=uuid4(),
    )

    with pytest.raises(DurableHarnessResumeError, match="RESUME_REJECTED"):
        await coordinator.restore(
            organization_id=org_id,
            actor_id=actor_id,
            request_id=run_id,
            run_id=run_id,
            actor_role="manager",
            current_tools=[make_tool(version="2.0")],
        )
    with pytest.raises(DurableHarnessResumeError, match="IDENTITY_MISMATCH"):
        await coordinator.restore(
            organization_id=org_id,
            actor_id=uuid4(),
            request_id=run_id,
            run_id=run_id,
            actor_role="manager",
            current_tools=[tool],
        )


@pytest.mark.asyncio
async def test_durable_resume_rejects_sensitive_plan_arguments_before_checkpoint_write():
    run_id, org_id, actor_id = uuid4(), uuid4(), uuid4()
    tool = make_tool()
    plan = make_plan(tool)
    unsafe = replace(plan.steps[0], arguments={"sku": "SKU-1", "api_key": "secret"})
    unsafe_plan = ExecutionPlan(
        plan_id=plan.plan_id,
        goal=plan.goal,
        steps=(unsafe, plan.steps[1]),
        final_response_instructions=plan.final_response_instructions,
    )
    persistence = ResumePersistenceFake(run_id)
    coordinator = DurableHarnessResumeCoordinator(
        SupabaseHarnessCheckpointStore(persistence)
    )

    with pytest.raises(DurableHarnessResumeError, match="CHECKPOINT_REJECTED"):
        await coordinator.save(
            make_snapshot(run_id, org_id, actor_id, run_id),
            plan=unsafe_plan,
            completed_results=(),
            current_step_id="step_1",
            lease_token=uuid4(),
        )
    assert persistence.steps == []


@pytest.mark.asyncio
async def test_durable_resume_returns_none_when_no_checkpoint_exists():
    run_id, org_id, actor_id = uuid4(), uuid4(), uuid4()
    coordinator = DurableHarnessResumeCoordinator(
        SupabaseHarnessCheckpointStore(ResumePersistenceFake(run_id))
    )

    result = await coordinator.restore(
        organization_id=org_id,
        actor_id=actor_id,
        request_id=run_id,
        run_id=run_id,
        actor_role="manager",
        current_tools=[make_tool()],
    )
    assert result is None
