from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from dang.core.agent import AgentCore
from dang.core.durable_recovery import (
    DurableHarnessAdmissionError,
    DurableHarnessRecoveryHandler,
)
from dang.core.durable_resume import DurableHarnessResumeCoordinator
from dang.core.durable_run import DurableRunCoordinator
from dang.core.durable_step_journal import DurableStepJournal
from dang.core.harness_persistence import SupabaseHarnessCheckpointStore
from dang.guardrails.engine import GuardedStep, GuardrailDecision
from dang.planner.planner import ExecutionPlan, PlannedStep
from dang.tools.contracts import (
    ExecutionStatus,
    RiskLevel,
    ToolDefinition,
    ToolExecutionResult,
    TrustedExecutionContext,
)
from dang.tools.recovery import ExternalExecutionState, RunRecoveryCoordinator
from dang.tools.supabase_execution_persistence import (
    AgentRunCreateOutcome,
    AgentRunCreateResult,
    RunLease,
    RunLeaseOutcome,
)


class DurablePersistenceFake:
    def __init__(self, *, run_id, status="queued", steps=None):
        self.run_id = run_id
        self.status = status
        self.steps = list(steps or [])
        self.created = status == "queued" and not self.steps
        self.lease_token = uuid4()
        self.worker_id = "agent-worker-1"
        self.finished_calls = []
        self.release_calls = []

    async def create_or_get_agent_run(self, **kwargs):
        outcome = (
            AgentRunCreateOutcome.CREATED
            if self.created
            else AgentRunCreateOutcome.REPLAYED
        )
        self.created = False
        return AgentRunCreateResult(outcome, self.run_id, self.status)

    async def claim_run(self, *, organization_id, run_id, worker_id, lease_seconds):
        self.worker_id = worker_id
        return RunLease(
            RunLeaseOutcome.ACQUIRED,
            run_id,
            self.lease_token,
            worker_id,
            datetime.now(UTC) + timedelta(seconds=lease_seconds),
        )

    async def renew_run_lease(
        self, *, organization_id, run_id, worker_id, lease_token, lease_seconds
    ):
        assert lease_token == self.lease_token
        return RunLease(
            RunLeaseOutcome.ACQUIRED,
            run_id,
            lease_token,
            worker_id,
            datetime.now(UTC) + timedelta(seconds=lease_seconds),
        )

    async def release_run_lease(self, **kwargs):
        self.release_calls.append(kwargs)
        return True

    async def finish_agent_run(self, **kwargs):
        self.finished_calls.append(kwargs)
        self.status = kwargs["status"]
        return True

    async def get_run_resume_state(self, *, organization_id, run_id):
        if run_id != self.run_id:
            return None
        return {"run_id": str(run_id), "steps": list(self.steps)}

    async def record_run_step(self, **kwargs):
        if kwargs["lease_token"] != self.lease_token:
            return False
        index = kwargs["step_index"]
        row = {
            "step_index": index,
            "step_type": kwargs["step_type"],
            "status": kwargs["status"],
            "input_snapshot": kwargs["input_snapshot"],
            "output_snapshot": kwargs["output_snapshot"],
            "tool_key": kwargs.get("tool_key"),
            "execution_target_ref": kwargs.get("execution_target_ref"),
            "idempotency_key": kwargs.get("idempotency_key"),
            "external_execution_id": kwargs.get("external_execution_id"),
        }
        if index == len(self.steps):
            self.steps.append(row)
        elif 0 <= index < len(self.steps):
            self.steps[index] = row
        else:
            return False
        return True


class Catalog:
    def __init__(self, tool):
        self.tool = tool

    async def list_available(self, organization_id):
        return [self.tool]


class Planner:
    def __init__(self, plan):
        self.plan_result = plan
        self.calls = 0

    async def plan(self, **kwargs):
        self.calls += 1
        return self.plan_result


class Guardrails:
    def __init__(self, plan):
        self.plan = plan

    async def evaluate_plan(self, **kwargs):
        return GuardrailDecision(
            plan_id=self.plan.plan_id,
            status="allowed",
            steps=tuple(
                GuardedStep(step.step_id, step.tool.tool_id if step.tool else None, False)
                for step in self.plan.steps
            ),
        )


class Dispatcher:
    def __init__(self, request_id):
        self.request_id = request_id
        self.calls = []

    async def dispatch(self, request, context):
        self.calls.append(request)
        return ToolExecutionResult(
            request_id=self.request_id,
            status=ExecutionStatus.SUCCEEDED,
            result={"quantity": 8},
        )


class Responder:
    def __init__(self):
        self.calls = 0

    async def generate(self, **kwargs):
        self.calls += 1
        return "Stock quantity: 8"


class Observer:
    async def get_execution_state(self, *, execution_target_ref, execution_id):
        return ExternalExecutionState(status="unknown")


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
                step_id="respond",
                kind="respond",
                purpose="Summarize stock",
                arguments={},
                depends_on=("step_1",),
                tool=None,
                risk_level=RiskLevel.LOW,
                approval_required=False,
            ),
        ),
        final_response_instructions="Summarize quantity",
    )


def make_core(*, store, tool, plan, dispatcher, responder):
    run_coordinator = DurableRunCoordinator(
        store=store, worker_id="agent-worker-1", lease_seconds=300
    )
    checkpoint_store = SupabaseHarnessCheckpointStore(store)
    resume_coordinator = DurableHarnessResumeCoordinator(checkpoint_store)
    step_journal = DurableStepJournal(store)
    recovery_coordinator = RunRecoveryCoordinator(
        persistence=store, observer=Observer()
    )
    recovery_handler = DurableHarnessRecoveryHandler(
        run_coordinator=run_coordinator,
        recovery_coordinator=recovery_coordinator,
        resume_coordinator=resume_coordinator,
        persistence=store,
    )
    core = AgentCore(
        tool_registry=Catalog(tool),
        planner=Planner(plan),
        guardrails=Guardrails(plan),
        dispatcher=dispatcher,
        responder=responder,
        durable_recovery_handler=recovery_handler,
        durable_run_coordinator=run_coordinator,
        durable_step_journal=step_journal,
        durable_resume_coordinator=resume_coordinator,
    )
    return core


def make_context(request_id):
    return TrustedExecutionContext(
        request_id=request_id,
        trace_id=uuid4(),
        organization_id=uuid4(),
        user_id=uuid4(),
        role="manager",
        permissions={"tool:inventory.read:execute"},
    )


@pytest.mark.asyncio
async def test_agent_core_durable_run_journals_before_dispatch_and_finishes_atomically():
    run_id, request_id = uuid4(), uuid4()
    context = make_context(request_id)
    tool = make_tool()
    plan = make_plan(tool)
    store = DurablePersistenceFake(run_id=run_id)
    dispatcher = Dispatcher(request_id)
    responder = Responder()
    core = make_core(
        store=store, tool=tool, plan=plan, dispatcher=dispatcher, responder=responder
    )

    result = await core.handle(
        user_request="Read stock SKU-1",
        context=context,
        language="en",
    )

    assert result.status == "completed"
    assert result.harness_snapshot.run_id == run_id
    assert len(dispatcher.calls) == 1
    assert store.status == "succeeded"
    assert store.finished_calls[-1]["status"] == "succeeded"
    assert [step["step_index"] for step in store.steps] == [0, 1, 2, 3]
    assert store.steps[0]["step_type"] == "harness.checkpoint.v1"
    assert store.steps[1]["step_type"] == "harness.tool_intent.v1"
    assert store.steps[1]["status"] == "succeeded"
    assert store.steps[2]["step_type"] == "harness.checkpoint.v1"
    assert store.steps[3]["step_type"] == "harness.checkpoint.v1"


@pytest.mark.asyncio
async def test_agent_core_terminal_replay_reuses_results_without_dispatching_tools_again():
    run_id, request_id = uuid4(), uuid4()
    context = make_context(request_id)
    tool = make_tool()
    plan = make_plan(tool)
    store = DurablePersistenceFake(run_id=run_id)
    dispatcher = Dispatcher(request_id)
    responder = Responder()
    core = make_core(
        store=store, tool=tool, plan=plan, dispatcher=dispatcher, responder=responder
    )

    first = await core.handle(
        user_request="Read stock SKU-1",
        context=context,
        language="en",
    )
    assert first.status == "completed"

    second = await core.handle(
        user_request="Read stock SKU-1",
        context=context,
        language="en",
    )

    assert second.status == "completed"
    assert len(dispatcher.calls) == 1
    assert responder.calls == 2


@pytest.mark.asyncio
async def test_agent_core_refuses_ambiguous_running_intent_before_planning_or_dispatch():
    run_id, request_id = uuid4(), uuid4()
    context = make_context(request_id)
    tool = make_tool()
    plan = make_plan(tool)
    store = DurablePersistenceFake(
        run_id=run_id,
        status="running",
        steps=[{
            "step_index": 0,
            "step_type": "harness.tool_intent.v1",
            "status": "running",
            "input_snapshot": {"step_id": "step_1"},
            "output_snapshot": {},
            "tool_key": "inventory.read",
            "execution_target_ref": "local.inventory.read",
            "idempotency_key": "a" * 64,
            "external_execution_id": None,
        }],
    )
    dispatcher = Dispatcher(request_id)
    core = make_core(
        store=store,
        tool=tool,
        plan=plan,
        dispatcher=dispatcher,
        responder=Responder(),
    )

    with pytest.raises(DurableHarnessAdmissionError):
        await core.handle(
            user_request="Read stock SKU-1",
            context=context,
            language="en",
        )

    assert dispatcher.calls == []
    assert store.release_calls
