from uuid import uuid4

import pytest

from dang.guardrails.engine import GuardrailDenied, GuardrailEngine
from dang.planner.planner import ArgumentBinding, ExecutionPlan, PlannedStep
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
    workflow_id="wf-1",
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
        workflow_id=workflow_id,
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
        workflow_id="wf-2",
    )
    execution_context = context().model_copy(update={"organization_id": organization_id})
    with pytest.raises(GuardrailDenied, match="changed"):
        await GuardrailEngine(
            tool_registry=RegistryFake(changed_tool)
        ).evaluate_plan(
            plan=plan(planned_tool),
            context=execution_context,
        )




@pytest.mark.parametrize(
    "policy_change",
    [
        {"risk_level": RiskLevel.HIGH},
        {"approval_required": True},
        {"timeout_seconds": 5},
        {
            "output_schema": {
                "type": "object",
                "properties": {"status": {"type": "string"}},
                "required": ["status"],
                "additionalProperties": False,
            }
        },
    ],
)
@pytest.mark.asyncio
async def test_guardrails_deny_same_version_tool_definition_drift(policy_change):
    organization_id = uuid4()
    planned_tool = tool(organization_id=organization_id)
    changed_tool = planned_tool.model_copy(update=policy_change)
    execution_context = context().model_copy(update={"organization_id": organization_id})

    with pytest.raises(GuardrailDenied, match="definition changed"):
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
async def test_guardrails_reject_response_step_before_tool_step():
    organization_id = uuid4()
    definition = tool(organization_id=organization_id)
    execution_context = context().model_copy(update={"organization_id": organization_id})
    original_tool_step = plan(definition).steps[0]
    response_step = PlannedStep(
        step_id="step_2",
        kind="respond",
        purpose="Respond too early",
        arguments={},
        depends_on=(),
        tool=None,
        risk_level=RiskLevel.LOW,
        approval_required=False,
    )
    invalid_plan = ExecutionPlan(
        plan_id=uuid4(),
        goal="Invalid response order",
        steps=(response_step, original_tool_step),
        final_response_instructions="Summarize",
    )

    with pytest.raises(GuardrailDenied, match="unique and final"):
        await GuardrailEngine(
            tool_registry=RegistryFake(definition)
        ).evaluate_plan(plan=invalid_plan, context=execution_context)


@pytest.mark.asyncio
async def test_guardrails_reject_duplicate_argument_binding_targets():
    organization_id = uuid4()
    definition = tool(organization_id=organization_id)
    execution_context = context().model_copy(update={"organization_id": organization_id})
    first_step = plan(definition).steps[0]
    second_step = PlannedStep(
        step_id="step_2",
        kind="tool",
        purpose="Use prior employee result",
        arguments={"employee_id": "placeholder"},
        depends_on=("step_1",),
        tool=definition,
        risk_level=RiskLevel.LOW,
        approval_required=False,
        bindings=(
            ArgumentBinding(
                target_pointer="/employee_id",
                source_step_id="step_1",
                source_pointer="/employee_id",
            ),
            ArgumentBinding(
                target_pointer="/employee_id",
                source_step_id="step_1",
                source_pointer="/employee_id",
            ),
        ),
    )
    invalid_plan = ExecutionPlan(
        plan_id=uuid4(),
        goal="Duplicate bindings",
        steps=(first_step, second_step),
        final_response_instructions="Summarize",
    )

    with pytest.raises(GuardrailDenied, match="targets must be unique"):
        await GuardrailEngine(
            tool_registry=RegistryFake(definition)
        ).evaluate_plan(plan=invalid_plan, context=execution_context)


@pytest.mark.asyncio
async def test_guardrails_reject_malformed_binding_source_pointer():
    organization_id = uuid4()
    definition = tool(organization_id=organization_id)
    execution_context = context().model_copy(update={"organization_id": organization_id})
    first_step = plan(definition).steps[0]
    second_step = PlannedStep(
        step_id="step_2",
        kind="tool",
        purpose="Use prior employee result",
        arguments={"employee_id": "placeholder"},
        depends_on=("step_1",),
        tool=definition,
        risk_level=RiskLevel.LOW,
        approval_required=False,
        bindings=(
            ArgumentBinding(
                target_pointer="/employee_id",
                source_step_id="step_1",
                source_pointer="/employee~2id",
            ),
        ),
    )
    invalid_plan = ExecutionPlan(
        plan_id=uuid4(),
        goal="Malformed binding pointer",
        steps=(first_step, second_step),
        final_response_instructions="Summarize",
    )

    with pytest.raises(GuardrailDenied, match="pointer is invalid"):
        await GuardrailEngine(
            tool_registry=RegistryFake(definition)
        ).evaluate_plan(plan=invalid_plan, context=execution_context)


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
