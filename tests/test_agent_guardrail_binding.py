from uuid import uuid4

import pytest

from dang.core.agent import AgentCore
from dang.guardrails.engine import GuardedStep, GuardrailDecision, GuardrailDenied
from dang.planner.planner import ExecutionPlan, PlannedStep
from dang.tools.contracts import RiskLevel, ToolDefinition, TrustedExecutionContext


def make_tool():
    return ToolDefinition(
        tool_id="inventory.lookup",
        version="1.0.0",
        description="Read inventory quantity",
        organization_id=None,
        enabled=True,
        allowed_roles={"owner", "admin", "manager"},
        risk_level=RiskLevel.LOW,
        approval_required=False,
        execution_provider="mcp",
        execution_target_ref="inventory-server-a",
        workflow_id=None,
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


class Registry:
    def __init__(self, tool):
        self.tool = tool

    async def list_available(self, organization_id):
        return [self.tool]


class Planner:
    def __init__(self, plan):
        self._plan = plan

    async def plan(self, **kwargs):
        return self._plan


class Guardrails:
    def __init__(self, decision):
        self.decision = decision

    async def evaluate_plan(self, **kwargs):
        return self.decision


class Dispatcher:
    def __init__(self):
        self.calls = []

    async def dispatch(self, request, context):
        self.calls.append((request, context))
        raise AssertionError("Mismatched guardrail decisions must fail closed")


class Responder:
    async def generate(self, **kwargs):
        return "unexpected"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("wrong_plan", "step_id", "tool_id", "approval_required", "status"),
    [
        (True, "step_1", "inventory.lookup", False, "allowed"),
        (False, "different_step", "inventory.lookup", False, "allowed"),
        (False, "step_1", "other.tool", False, "allowed"),
        (False, "step_1", "inventory.lookup", True, "allowed"),
        (False, "step_1", "inventory.lookup", False, "approval_required"),
    ],
)
async def test_agent_core_rejects_guardrail_decision_not_bound_to_exact_plan(
    wrong_plan, step_id, tool_id, approval_required, status
):
    tool = make_tool()
    plan = ExecutionPlan(
        plan_id=uuid4(),
        goal="Read stock",
        steps=(
            PlannedStep(
                step_id="step_1",
                kind="tool",
                purpose="Read the current stock",
                arguments={"sku": "SKU-100"},
                depends_on=(),
                tool=tool,
                risk_level=RiskLevel.LOW,
                approval_required=False,
            ),
        ),
        final_response_instructions="Report the stock",
    )
    context = TrustedExecutionContext(
        request_id=uuid4(),
        trace_id=uuid4(),
        organization_id=uuid4(),
        user_id=uuid4(),
        role="manager",
        permissions={"tool:inventory.lookup:execute"},
    )
    decision = GuardrailDecision(
        plan_id=uuid4() if wrong_plan else plan.plan_id,
        status=status,
        steps=(GuardedStep(step_id, tool_id, approval_required),),
    )
    dispatcher = Dispatcher()
    core = AgentCore(
        tool_registry=Registry(tool),
        planner=Planner(plan),
        guardrails=Guardrails(decision),
        dispatcher=dispatcher,
        responder=Responder(),
    )

    with pytest.raises(GuardrailDenied):
        await core.handle(
            user_request="Read SKU-100 stock",
            context=context,
            language="en",
        )

    assert dispatcher.calls == []
