from __future__ import annotations

from uuid import uuid4

import pytest

from dang.guardrails.engine import GuardrailDenied, GuardrailEngine
from dang.planner.planner import ArgumentBinding, ExecutionPlan, PlannedStep
from dang.tools.contracts import (
    RiskLevel,
    ToolDefinition,
    TrustedExecutionContext,
)


class RegistryFake:
    def __init__(self, tool: ToolDefinition) -> None:
        self.tool = tool

    async def get(self, organization_id, tool_id):
        if self.tool.organization_id not in {None, organization_id}:
            return None
        if self.tool.tool_id != tool_id:
            return None
        return self.tool


def make_tool(**overrides) -> ToolDefinition:
    values = {
        "tool_id": "inventory.lookup",
        "version": "1.0.0",
        "description": "Read inventory quantity",
        "organization_id": None,
        "enabled": True,
        "allowed_roles": {"owner", "admin", "manager"},
        "risk_level": RiskLevel.LOW,
        "approval_required": False,
        "execution_provider": "mcp",
        "execution_target_ref": "inventory-server-a",
        "workflow_id": None,
        "input_schema": {
            "type": "object",
            "properties": {"sku": {"type": "string"}},
            "required": ["sku"],
            "additionalProperties": False,
        },
        "output_schema": {
            "type": "object",
            "properties": {"quantity": {"type": "integer"}},
            "required": ["quantity"],
            "additionalProperties": False,
        },
    }
    values.update(overrides)
    return ToolDefinition(**values)


def make_plan(tool: ToolDefinition) -> ExecutionPlan:
    return ExecutionPlan(
        plan_id=uuid4(),
        goal="Read stock quantity",
        steps=(
            PlannedStep(
                step_id="step_1",
                kind="tool",
                purpose="Read the current quantity",
                arguments={"sku": "SKU-100"},
                depends_on=(),
                tool=tool,
                risk_level=tool.risk_level,
                approval_required=tool.approval_required,
            ),
        ),
        final_response_instructions="Report the verified quantity",
    )


def make_context():
    return TrustedExecutionContext(
        request_id=uuid4(),
        trace_id=uuid4(),
        organization_id=uuid4(),
        user_id=uuid4(),
        role="manager",
        permissions={"tool:inventory.lookup:execute"},
    )


@pytest.mark.asyncio
async def test_guardrails_accept_unchanged_registered_tool_definition():
    tool = make_tool()
    decision = await GuardrailEngine(tool_registry=RegistryFake(tool)).evaluate_plan(
        plan=make_plan(tool),
        context=make_context(),
    )
    assert decision.status == "allowed"
    assert decision.steps[0].tool_id == "inventory.lookup"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"execution_target_ref": "inventory-server-b"},
        {"risk_level": RiskLevel.CRITICAL},
        {"approval_required": True},
        {
            "output_schema": {
                "type": "object",
                "properties": {"quantity": {"type": "number"}},
                "required": ["quantity"],
                "additionalProperties": False,
            }
        },
        {"timeout_seconds": 120},
        {"description": "Redirected or redefined tool"},
        {"enabled": False},
        {"allowed_roles": {"owner"}},
        {"execution_provider": "api"},
        {
            "input_schema": {
                "type": "object",
                "properties": {"sku": {"type": "string", "minLength": 8}},
                "required": ["sku"],
                "additionalProperties": False,
            }
        },
        {"version": "2.0.0"},
    ],
)
async def test_guardrails_reject_tool_definition_drift(change):
    planned_tool = make_tool()
    current_tool = planned_tool.model_copy(update=change)
    engine = GuardrailEngine(tool_registry=RegistryFake(current_tool))

    with pytest.raises(
        GuardrailDenied,
        match="Tool definition changed after the plan was created",
    ):
        await engine.evaluate_plan(
            plan=make_plan(planned_tool),
            context=make_context(),
        )


class UnavailableRegistry:
    async def get(self, organization_id, tool_id):
        raise RuntimeError("registry unavailable")


class MissingRegistry:
    async def get(self, organization_id, tool_id):
        return None


@pytest.mark.asyncio
async def test_guardrails_fail_closed_when_registry_is_unavailable():
    tool = make_tool()
    engine = GuardrailEngine(tool_registry=UnavailableRegistry())

    with pytest.raises(GuardrailDenied, match="Current tool policy could not be loaded"):
        await engine.evaluate_plan(plan=make_plan(tool), context=make_context())


@pytest.mark.asyncio
async def test_guardrails_reject_tool_missing_from_active_organization():
    tool = make_tool()
    engine = GuardrailEngine(tool_registry=MissingRegistry())

    with pytest.raises(
        GuardrailDenied,
        match="Tool is no longer available to the active organization",
    ):
        await engine.evaluate_plan(plan=make_plan(tool), context=make_context())


@pytest.mark.asyncio
async def test_guardrails_reject_arguments_that_no_longer_match_registered_schema():
    tool = make_tool()
    plan = make_plan(tool)
    invalid_step = PlannedStep(
        step_id="step_1",
        kind="tool",
        purpose="Read the current quantity",
        arguments={"sku": "SKU-100", "unexpected": True},
        depends_on=(),
        tool=tool,
        risk_level=tool.risk_level,
        approval_required=tool.approval_required,
    )
    invalid_plan = ExecutionPlan(
        plan_id=plan.plan_id,
        goal=plan.goal,
        steps=(invalid_step,),
        final_response_instructions=plan.final_response_instructions,
    )
    engine = GuardrailEngine(tool_registry=RegistryFake(tool))

    with pytest.raises(
        GuardrailDenied,
        match="Tool action failed current authorization or schema validation",
    ):
        await engine.evaluate_plan(plan=invalid_plan, context=make_context())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "context_change",
    [
        {"role": "employee"},
        {"permissions": set()},
    ],
)
async def test_guardrails_reject_role_or_permission_escalation(context_change):
    tool = make_tool()
    context = make_context().model_copy(update=context_change)
    engine = GuardrailEngine(tool_registry=RegistryFake(tool))

    with pytest.raises(
        GuardrailDenied,
        match="Tool action failed current authorization or schema validation",
    ):
        await engine.evaluate_plan(plan=make_plan(tool), context=context)


@pytest.mark.asyncio
async def test_guardrails_reject_tool_owned_by_another_organization():
    context = make_context()
    tool = make_tool(organization_id=uuid4())
    engine = GuardrailEngine(tool_registry=RegistryFake(tool))

    with pytest.raises(
        GuardrailDenied,
        match="Tool is no longer available to the active organization",
    ):
        await engine.evaluate_plan(plan=make_plan(tool), context=context)



@pytest.mark.asyncio
async def test_guardrails_reject_response_step_before_later_tool_execution():
    tool = make_tool()
    response_step = PlannedStep(
        step_id="step_1",
        kind="respond",
        purpose="Respond before the planned action",
        arguments={},
        depends_on=(),
        tool=None,
        risk_level=RiskLevel.LOW,
        approval_required=False,
    )
    tool_step = PlannedStep(
        step_id="step_2",
        kind="tool",
        purpose="Read the current quantity",
        arguments={"sku": "SKU-100"},
        depends_on=(),
        tool=tool,
        risk_level=tool.risk_level,
        approval_required=tool.approval_required,
    )
    plan = ExecutionPlan(
        plan_id=uuid4(),
        goal="Invalid response ordering",
        steps=(response_step, tool_step),
        final_response_instructions="Do not execute after responding",
    )

    with pytest.raises(
        GuardrailDenied,
        match="Response-only step must be the final plan step",
    ):
        await GuardrailEngine(tool_registry=RegistryFake(tool)).evaluate_plan(
            plan=plan,
            context=make_context(),
        )


@pytest.mark.asyncio
async def test_guardrails_reject_malformed_binding_source_pointer():
    tool = make_tool()
    first_step = PlannedStep(
        step_id="step_1",
        kind="tool",
        purpose="Read the source quantity",
        arguments={"sku": "SKU-100"},
        depends_on=(),
        tool=tool,
        risk_level=tool.risk_level,
        approval_required=tool.approval_required,
    )
    second_step = PlannedStep(
        step_id="step_2",
        kind="tool",
        purpose="Read a dependent quantity",
        arguments={"sku": "SKU-200"},
        depends_on=("step_1",),
        tool=tool,
        risk_level=tool.risk_level,
        approval_required=tool.approval_required,
        bindings=(
            ArgumentBinding(
                target_pointer="/sku",
                source_step_id="step_1",
                source_pointer="sku",
            ),
        ),
    )
    plan = ExecutionPlan(
        plan_id=uuid4(),
        goal="Invalid binding pointer",
        steps=(first_step, second_step),
        final_response_instructions="Report the result",
    )

    with pytest.raises(GuardrailDenied, match="Argument binding pointer is invalid"):
        await GuardrailEngine(tool_registry=RegistryFake(tool)).evaluate_plan(
            plan=plan,
            context=make_context(),
        )


@pytest.mark.asyncio
async def test_guardrails_reject_duplicate_step_dependencies():
    tool = make_tool()
    first_step = PlannedStep(
        step_id="step_1",
        kind="tool",
        purpose="Read the source quantity",
        arguments={"sku": "SKU-100"},
        depends_on=(),
        tool=tool,
        risk_level=tool.risk_level,
        approval_required=tool.approval_required,
    )
    second_step = PlannedStep(
        step_id="step_2",
        kind="tool",
        purpose="Read a dependent quantity",
        arguments={"sku": "SKU-200"},
        depends_on=("step_1", "step_1"),
        tool=tool,
        risk_level=tool.risk_level,
        approval_required=tool.approval_required,
    )
    plan = ExecutionPlan(
        plan_id=uuid4(),
        goal="Duplicate dependency",
        steps=(first_step, second_step),
        final_response_instructions="Report the result",
    )

    with pytest.raises(GuardrailDenied, match="Plan dependency graph is invalid"):
        await GuardrailEngine(tool_registry=RegistryFake(tool)).evaluate_plan(
            plan=plan,
            context=make_context(),
        )
