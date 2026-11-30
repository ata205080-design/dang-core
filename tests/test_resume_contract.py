from uuid import uuid4

import pytest

from dang.core.resume_contract import (
    ResumeContractError,
    encode_resume_envelope,
    restore_resume_envelope,
)
from dang.planner.planner import ExecutionPlan, PlannedStep
from dang.tools.contracts import (
    ExecutionStatus,
    RiskLevel,
    ToolDefinition,
    ToolExecutionResult,
)


def make_tool(*, version="1.0.0", roles=None, organization_id=None):
    return ToolDefinition(
        tool_id="hr.lookup",
        version=version,
        description="Look up an employee",
        organization_id=organization_id,
        enabled=True,
        allowed_roles={"manager"} if roles is None else roles,
        risk_level=RiskLevel.LOW,
        approval_required=False,
        workflow_id="hr-lookup-v1",
        input_schema={
            "type": "object",
            "properties": {"employee_id": {"type": "string"}},
            "required": ["employee_id"],
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {"department": {"type": "string"}},
            "required": ["department"],
            "additionalProperties": False,
        },
    )


def make_plan(tool):
    return ExecutionPlan(
        plan_id=uuid4(),
        goal="Look up employee department",
        steps=(
            PlannedStep(
                step_id="step_1",
                kind="tool",
                purpose="Look up employee",
                arguments={"employee_id": "E-100"},
                depends_on=(),
                tool=tool,
                risk_level=RiskLevel.LOW,
                approval_required=False,
            ),
            PlannedStep(
                step_id="step_2",
                kind="respond",
                purpose="Summarize the result",
                arguments={},
                depends_on=("step_1",),
                tool=None,
                risk_level=RiskLevel.LOW,
                approval_required=False,
            ),
        ),
        final_response_instructions="Summarize the department",
    )


def make_result():
    return ToolExecutionResult(
        request_id=uuid4(),
        status=ExecutionStatus.SUCCEEDED,
        result={"department": "Finance"},
    )


def test_resume_envelope_round_trip_uses_current_authorized_tool_catalog():
    organization_id = uuid4()
    tool = make_tool(organization_id=organization_id)
    plan = make_plan(tool)
    result = make_result()

    payload = encode_resume_envelope(
        plan=plan,
        completed_results=(("step_1", result),),
    )
    restored_plan, restored_results = restore_resume_envelope(
        payload,
        current_tools=[tool],
        organization_id=organization_id,
        actor_role="manager",
    )

    assert restored_plan.plan_id == plan.plan_id
    assert restored_plan.steps[0].tool == tool
    assert restored_plan.steps[1].depends_on == ("step_1",)
    assert restored_results["step_1"].result == {"department": "Finance"}


def test_restore_rejects_tool_version_drift():
    organization_id = uuid4()
    payload = encode_resume_envelope(plan=make_plan(make_tool()))
    with pytest.raises(ResumeContractError, match="TOOL_NOT_CURRENTLY_AUTHORIZED"):
        restore_resume_envelope(
            payload,
            current_tools=[make_tool(version="2.0.0")],
            organization_id=organization_id,
            actor_role="manager",
        )


def test_restore_rejects_tool_that_is_no_longer_authorized_for_role():
    payload = encode_resume_envelope(plan=make_plan(make_tool()))
    with pytest.raises(ResumeContractError, match="TOOL_NOT_CURRENTLY_AUTHORIZED"):
        restore_resume_envelope(
            payload,
            current_tools=[make_tool(roles={"owner"})],
            organization_id=uuid4(),
            actor_role="manager",
        )


def test_restore_rejects_tool_scoped_to_another_organization():
    payload = encode_resume_envelope(plan=make_plan(make_tool()))
    with pytest.raises(ResumeContractError, match="TOOL_NOT_CURRENTLY_AUTHORIZED"):
        restore_resume_envelope(
            payload,
            current_tools=[make_tool(organization_id=uuid4())],
            organization_id=uuid4(),
            actor_role="manager",
        )


def test_encoder_rejects_sensitive_arguments_and_non_successful_results():
    sensitive_tool = make_tool()
    plan = make_plan(sensitive_tool)
    unsafe_step = plan.steps[0].model_copy(
        update={"arguments": {"employee_id": "E-100", "api_key": "do-not-store"}}
    )
    unsafe_plan = ExecutionPlan(
        plan_id=plan.plan_id,
        goal=plan.goal,
        steps=(unsafe_step, plan.steps[1]),
        final_response_instructions=plan.final_response_instructions,
    )
    with pytest.raises(ResumeContractError, match="SENSITIVE_FIELD"):
        encode_resume_envelope(plan=unsafe_plan)

    failed = ToolExecutionResult(
        request_id=uuid4(),
        status=ExecutionStatus.FAILED,
        error_code="TEMPORARY_FAILURE",
    )
    with pytest.raises(ResumeContractError, match="ONLY_SUCCESSFUL"):
        encode_resume_envelope(
            plan=plan,
            completed_results=(("step_1", failed),),
        )


def test_restore_rejects_modified_completed_result_and_unknown_step():
    tool = make_tool()
    payload = encode_resume_envelope(
        plan=make_plan(tool),
        completed_results=(("step_1", make_result()),),
    )
    payload["completed_steps"][0]["step_id"] = "step_unknown"
    with pytest.raises(ResumeContractError, match="COMPLETED_STEP_INVALID"):
        restore_resume_envelope(
            payload,
            current_tools=[tool],
            organization_id=uuid4(),
            actor_role="manager",
        )


def test_resume_envelope_is_bounded():
    tool = make_tool()
    plan = make_plan(tool)
    large_step = plan.steps[0].model_copy(
        update={"arguments": {"employee_id": "x" * (41 * 1024)}}
    )
    oversized = ExecutionPlan(
        plan_id=plan.plan_id,
        goal=plan.goal,
        steps=(large_step, plan.steps[1]),
        final_response_instructions=plan.final_response_instructions,
    )
    with pytest.raises(ResumeContractError, match="TOO_LARGE"):
        encode_resume_envelope(plan=oversized)
