from uuid import uuid4

import pytest

from dang.guardrails.engine import GuardrailDenied, GuardrailEngine
from dang.planner.planner import ExecutionPlan, PlannedStep
from dang.tools.contracts import RiskLevel, ToolDefinition, TrustedExecutionContext


class RegistryFake:
    def __init__(self, tool):
        self.tool = tool
        self.calls = []

    async def get(self, organization_id, tool_id):
        self.calls.append((organization_id, tool_id))
        if self.tool and self.tool.tool_id == tool_id:
            return self.tool
        return None


def tool(
    *,
    organization_id=None,
    version="1.0.0",
    risk=RiskLevel.LOW,
    approval=False,
    enabled=True,
    execution_target_ref="local.inventory.read",
    allowed_roles=None,
):
    return ToolDefinition(
        tool_id="hr.lookup",
        version=version,
        description="Look up HR information",
        organization_id=organization_id,
        enabled=enabled,
        allowed_roles=allowed_roles or {"owner", "manager"},
        risk_level=risk,
        approval_required=approval,
        execution_target_ref=execution_target_ref,
        input_schema={
            "type": "object",
            "properties": {"employee_id": {"type": "string"}},
            "required": ["employee_id"],
            "additionalProperties": False,
        },
    )


def context(*, permissions=None, role="manager"):
    return TrustedExecutionContext(
        request_id=uuid4(),
        trace_id=uuid4(),
        organization_id=uuid4(),
        user_id=uuid4(),
        role=role,
        permissions=(
            {"tool:hr.lookup:execute"} if permissions is None else permissions
        ),
    )


def plan(definition):
    return ExecutionPlan(
        plan_id=uuid4(),
        goal="Look up HR information",
        steps=(
            PlannedStep(
                step_id="step_1",
                kind="tool",
                purpose="Look up record",
                arguments={"employee_id": "E-100"},
                depends_on=(),
                tool=definition,
                risk_level=definition.risk_level,
                approval_required=definition.approval_required,
            ),
        ),
        final_response_instructions="Summarize verified results",
    )


@pytest.mark.asyncio
async def test_guardrails_recheck_live_tool_and_authorize_low_risk_step():
    organization_id = uuid4()
    definition = tool(organization_id=organization_id)
    registry = RegistryFake(definition)
    execution_context = context().model_copy(
        update={"organization_id": organization_id}
    )
    decision = await GuardrailEngine(tool_registry=registry).evaluate_plan(
        plan=plan(definition),
        context=execution_context,
    )
    assert decision.status == "allowed"
    assert decision.steps[0].tool_id == "hr.lookup"
    assert registry.calls == [(organization_id, "hr.lookup")]


@pytest.mark.asyncio
async def test_guardrails_require_human_approval_for_high_risk_action():
    organization_id = uuid4()
    definition = tool(
        organization_id=organization_id,
        risk=RiskLevel.HIGH,
        approval=True,
    )
    execution_context = context().model_copy(
        update={"organization_id": organization_id}
    )
    decision = await GuardrailEngine(
        tool_registry=RegistryFake(definition)
    ).evaluate_plan(
        plan=plan(definition),
        context=execution_context,
    )
    assert decision.status == "approval_required"
    assert decision.steps[0].approval_required is True


@pytest.mark.asyncio
async def test_guardrails_deny_disabled_tool_after_plan_was_created():
    organization_id = uuid4()
    planned_tool = tool(organization_id=organization_id)
    disabled_tool = tool(organization_id=organization_id, enabled=False)
    execution_context = context().model_copy(update={"organization_id": organization_id})
    with pytest.raises(GuardrailDenied, match="authorization or schema"):
        await GuardrailEngine(
            tool_registry=RegistryFake(disabled_tool)
        ).evaluate_plan(
            plan=plan(planned_tool),
            context=execution_context,
        )


@pytest.mark.asyncio
async def test_guardrails_deny_tool_version_or_workflow_changed_after_planning():
    organization_id = uuid4()
    planned_tool = tool(organization_id=organization_id)
    changed_tool = tool(
        organization_id=organization_id,
        version="2.0.0",
        execution_target_ref="local.inventory.delete",
    )
    execution_context = context().model_copy(update={"organization_id": organization_id})
    with pytest.raises(GuardrailDenied, match="changed"):
        await GuardrailEngine(
            tool_registry=RegistryFake(changed_tool)
        ).evaluate_plan(
            plan=plan(planned_tool),
            context=execution_context,
        )


@pytest.mark.asyncio
async def test_guardrails_deny_missing_permission_and_cross_tenant_tool():
    organization_id = uuid4()
    definition = tool(organization_id=organization_id)
    execution_context = context(permissions=set()).model_copy(
        update={"organization_id": organization_id}
    )
    with pytest.raises(GuardrailDenied, match="authorization"):
        await GuardrailEngine(
            tool_registry=RegistryFake(definition)
        ).evaluate_plan(
            plan=plan(definition),
            context=execution_context,
        )

    cross_tenant_tool = tool(organization_id=uuid4())
    with pytest.raises(GuardrailDenied, match="authorization"):
        await GuardrailEngine(
            tool_registry=RegistryFake(cross_tenant_tool)
        ).evaluate_plan(
            plan=plan(cross_tenant_tool),
            context=execution_context,
        )


@pytest.mark.asyncio
async def test_guardrails_validate_plan_dependency_order_and_response_only_steps():
    response_step = PlannedStep(
        step_id="step_1",
        kind="respond",
        purpose="Answer directly",
        arguments={},
        depends_on=(),
        tool=None,
        risk_level=RiskLevel.LOW,
        approval_required=False,
    )
    valid_plan = ExecutionPlan(
        plan_id=uuid4(),
        goal="Explain RAG",
        steps=(response_step,),
        final_response_instructions="Be concise",
    )
    decision = await GuardrailEngine(
        tool_registry=RegistryFake(None)
    ).evaluate_plan(plan=valid_plan, context=context())
    assert decision.status == "allowed"

    invalid_step = PlannedStep(
        step_id="step_2",
        kind="respond",
        purpose="Invalid dependency",
        arguments={},
        depends_on=("step_1",),
        tool=None,
        risk_level=RiskLevel.LOW,
        approval_required=False,
    )
    invalid_plan = ExecutionPlan(
        plan_id=uuid4(),
        goal="Invalid",
        steps=(invalid_step,),
        final_response_instructions="No",
    )
    with pytest.raises(GuardrailDenied, match="dependency"):
        await GuardrailEngine(
            tool_registry=RegistryFake(None)
        ).evaluate_plan(plan=invalid_plan, context=context())
