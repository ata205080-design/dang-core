from __future__ import annotations

from uuid import uuid4

import pytest

from dang.guardrails.engine import GuardrailDenied, GuardrailEngine
from dang.planner.planner import ExecutionPlan, PlannedStep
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
async def test_guardrails_reject_same_version_tool_semantic_drift(change):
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
