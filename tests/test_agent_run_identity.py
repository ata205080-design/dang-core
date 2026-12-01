from uuid import uuid4

import pytest

from dang.core.agent import AgentCore
from dang.guardrails.engine import GuardedStep, GuardrailDecision
from dang.planner.planner import ExecutionPlan, PlannedStep
from dang.tools.contracts import RiskLevel, TrustedExecutionContext


class Registry:
    async def list_available(self, organization_id):
        return []


class Planner:
    def __init__(self, plan):
        self._plan = plan

    async def plan(self, **kwargs):
        return self._plan


class Guardrails:
    async def evaluate_plan(self, *, plan, context):
        return GuardrailDecision(
            plan_id=plan.plan_id,
            status="allowed",
            steps=(GuardedStep("respond", None, False),),
        )


class Responder:
    async def generate(self, **kwargs):
        return "ok"


class Dispatcher:
    async def dispatch(self, *args, **kwargs):
        raise AssertionError("A response-only plan must not dispatch tools")


@pytest.mark.asyncio
async def test_transient_harness_run_id_is_not_the_http_request_id():
    request_id = uuid4()
    organization_id = uuid4()
    actor_id = uuid4()
    context = TrustedExecutionContext(
        request_id=request_id,
        trace_id=uuid4(),
        organization_id=organization_id,
        user_id=actor_id,
        role="owner",
        permissions=set(),
    )
    plan = ExecutionPlan(
        plan_id=uuid4(),
        goal="Answer without tools",
        steps=(
            PlannedStep(
                step_id="respond",
                kind="respond",
                purpose="Return the answer",
                arguments={},
                depends_on=(),
                tool=None,
                risk_level=RiskLevel.LOW,
                approval_required=False,
            ),
        ),
        final_response_instructions="Answer briefly",
    )
    core = AgentCore(
        tool_registry=Registry(),
        planner=Planner(plan),
        guardrails=Guardrails(),
        dispatcher=Dispatcher(),
        responder=Responder(),
    )

    result = await core.handle(
        user_request="What is RAG?",
        context=context,
        language="en",
    )

    assert result.status == "completed"
    assert result.harness_snapshot is not None
    assert result.harness_snapshot.run_id != request_id
    assert result.harness_snapshot.request_id == request_id
    assert result.harness_snapshot.organization_id == organization_id
    assert result.harness_snapshot.actor_id == actor_id
