from dataclasses import replace
from uuid import UUID, uuid4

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

ORGANIZATION_ID = UUID("11111111-1111-4111-8111-111111111111")
ACTOR_ID = UUID("22222222-2222-4222-8222-222222222222")
REQUEST_ID = UUID("33333333-3333-4333-8333-333333333333")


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
        execution_target_ref="local.hr.lookup",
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


def make_result(request_id=REQUEST_ID):
    return ToolExecutionResult(
        request_id=request_id,
        status=ExecutionStatus.SUCCEEDED,
        result={"department": "Finance"},
    )


def test_resume_envelope_round_trip_uses_current_authorized_tool_catalog():
    organization_id = ORGANIZATION_ID
    tool = make_tool(organization_id=organization_id)
    plan = make_plan(tool)
    result = make_result()

    payload = encode_resume_envelope(
        plan=plan,
        organization_id=ORGANIZATION_ID,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
        completed_results=(("step_1", result),),
    )
    restored_plan, restored_results = restore_resume_envelope(
        payload,
        current_tools=[tool],
        organization_id=organization_id,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
        actor_role="manager",
    )

    assert restored_plan.plan_id == plan.plan_id
    assert restored_plan.steps[0].tool == tool
    assert restored_plan.steps[1].depends_on == ("step_1",)
    assert restored_results["step_1"].result == {"department": "Finance"}


def test_restore_rejects_tool_version_drift():
    organization_id = ORGANIZATION_ID
    payload = encode_resume_envelope(
        plan=make_plan(make_tool()),
        organization_id=ORGANIZATION_ID,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
    )
    with pytest.raises(ResumeContractError, match="TOOL_NOT_CURRENTLY_AUTHORIZED"):
        restore_resume_envelope(
            payload,
            current_tools=[make_tool(version="2.0.0")],
            organization_id=organization_id,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
            actor_role="manager",
        )


def test_restore_rejects_tool_that_is_no_longer_authorized_for_role():
    payload = encode_resume_envelope(
        plan=make_plan(make_tool()),
        organization_id=ORGANIZATION_ID,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
    )
    with pytest.raises(ResumeContractError, match="TOOL_NOT_CURRENTLY_AUTHORIZED"):
        restore_resume_envelope(
            payload,
            current_tools=[make_tool(roles={"owner"})],
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
            actor_role="manager",
        )


def test_restore_rejects_tool_scoped_to_another_organization():
    payload = encode_resume_envelope(
        plan=make_plan(make_tool()),
        organization_id=ORGANIZATION_ID,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
    )
    with pytest.raises(ResumeContractError, match="TOOL_NOT_CURRENTLY_AUTHORIZED"):
        restore_resume_envelope(
            payload,
            current_tools=[make_tool(organization_id=uuid4())],
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
            actor_role="manager",
        )


def test_encoder_rejects_sensitive_arguments_and_non_successful_results():
    sensitive_tool = make_tool()
    plan = make_plan(sensitive_tool)
    unsafe_step = replace(
        plan.steps[0],
        arguments={"employee_id": "E-100", "api_key": "do-not-store"},
    )
    unsafe_plan = ExecutionPlan(
        plan_id=plan.plan_id,
        goal=plan.goal,
        steps=(unsafe_step, plan.steps[1]),
        final_response_instructions=plan.final_response_instructions,
    )
    with pytest.raises(ResumeContractError, match="SENSITIVE_FIELD"):
        encode_resume_envelope(
            plan=unsafe_plan,
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
        )

    failed = ToolExecutionResult(
        request_id=REQUEST_ID,
        status=ExecutionStatus.FAILED,
        error_code="TEMPORARY_FAILURE",
    )
    with pytest.raises(ResumeContractError, match="ONLY_SUCCESSFUL"):
        encode_resume_envelope(
            plan=plan,
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
            completed_results=(("step_1", failed),),
        )


def test_restore_rejects_modified_completed_result_and_unknown_step():
    tool = make_tool()
    payload = encode_resume_envelope(
        plan=make_plan(tool),
        organization_id=ORGANIZATION_ID,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
        completed_results=(("step_1", make_result()),),
    )
    payload["completed_steps"][0]["step_id"] = "step_unknown"
    with pytest.raises(ResumeContractError, match="COMPLETED_STEP_INVALID"):
        restore_resume_envelope(
            payload,
            current_tools=[tool],
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
            actor_role="manager",
        )


def test_resume_envelope_is_bounded():
    tool = make_tool()
    plan = make_plan(tool)
    large_step = replace(
        plan.steps[0],
        arguments={"employee_id": "x" * (41 * 1024)},
    )
    oversized = ExecutionPlan(
        plan_id=plan.plan_id,
        goal=plan.goal,
        steps=(large_step, plan.steps[1]),
        final_response_instructions=plan.final_response_instructions,
    )
    with pytest.raises(ResumeContractError, match="TOO_LARGE"):
        encode_resume_envelope(
            plan=oversized,
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
        )


def test_resume_envelope_is_bound_to_original_actor_and_request():
    payload = encode_resume_envelope(
        plan=make_plan(make_tool()),
        organization_id=ORGANIZATION_ID,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
    )
    with pytest.raises(ResumeContractError, match="TENANT_ACTOR_OR_REQUEST_MISMATCH"):
        restore_resume_envelope(
            payload,
            current_tools=[make_tool()],
            organization_id=ORGANIZATION_ID,
            actor_id=uuid4(),
            request_id=REQUEST_ID,
            actor_role="manager",
        )
    with pytest.raises(ResumeContractError, match="TENANT_ACTOR_OR_REQUEST_MISMATCH"):
        restore_resume_envelope(
            payload,
            current_tools=[make_tool()],
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=uuid4(),
            actor_role="manager",
        )


def test_restore_rejects_success_result_from_another_request():
    tool = make_tool()
    payload = encode_resume_envelope(
        plan=make_plan(tool),
        organization_id=ORGANIZATION_ID,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
        completed_results=(("step_1", make_result()),),
    )
    payload["completed_steps"][0]["result"]["request_id"] = str(uuid4())
    with pytest.raises(ResumeContractError, match="RESULT_REQUEST_SCOPE_MISMATCH"):
        restore_resume_envelope(
            payload,
            current_tools=[tool],
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
            actor_role="manager",
        )


def test_restore_rejects_success_result_that_no_longer_matches_output_schema():
    tool = make_tool()
    payload = encode_resume_envelope(
        plan=make_plan(tool),
        organization_id=ORGANIZATION_ID,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
        completed_results=(("step_1", make_result()),),
    )
    payload["completed_steps"][0]["result"]["result"] = {"unexpected": True}
    with pytest.raises(ResumeContractError, match="RESULT_SCHEMA_INVALID"):
        restore_resume_envelope(
            payload,
            current_tools=[tool],
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
            actor_role="manager",
        )


def test_restore_never_bypasses_approval_required_tool_steps():
    tool = make_tool()
    approval_tool = tool.model_copy(update={"approval_required": True})
    plan = make_plan(approval_tool)
    approval_step = replace(plan.steps[0], approval_required=True)
    plan = ExecutionPlan(
        plan_id=plan.plan_id,
        goal=plan.goal,
        steps=(approval_step, plan.steps[1]),
        final_response_instructions=plan.final_response_instructions,
    )
    payload = encode_resume_envelope(
        plan=plan,
        organization_id=ORGANIZATION_ID,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
    )
    with pytest.raises(ResumeContractError, match="APPROVAL_GATE_REQUIRED"):
        restore_resume_envelope(
            payload,
            current_tools=[approval_tool],
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
            actor_role="manager",
        )


def test_restore_normalizes_actor_role_before_catalog_authorization():
    organization_id = ORGANIZATION_ID
    tool = make_tool(organization_id=organization_id)
    payload = encode_resume_envelope(
        plan=make_plan(tool),
        organization_id=ORGANIZATION_ID,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
    )
    restored_plan, _ = restore_resume_envelope(
        payload,
        current_tools=[tool],
        organization_id=organization_id,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
        actor_role=" MANAGER ",
    )
    assert restored_plan.steps[0].tool == tool


def test_restore_rejects_step_ids_outside_planner_contract():
    tool = make_tool()
    payload = encode_resume_envelope(
        plan=make_plan(tool),
        organization_id=ORGANIZATION_ID,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
    )
    payload["plan"]["steps"][0]["step_id"] = "arbitrary-step"
    with pytest.raises(ResumeContractError, match="PLAN_STEP_ID_INVALID"):
        restore_resume_envelope(
            payload,
            current_tools=[tool],
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
            actor_role="manager",
        )


def test_restore_rejects_duplicate_dependencies():
    tool = make_tool()
    payload = encode_resume_envelope(
        plan=make_plan(tool),
        organization_id=ORGANIZATION_ID,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
    )
    payload["plan"]["steps"][1]["depends_on"] = ["step_1", "step_1"]
    with pytest.raises(ResumeContractError, match="PLAN_DEPENDENCY_INVALID"):
        restore_resume_envelope(
            payload,
            current_tools=[tool],
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
            actor_role="manager",
        )


def test_restore_rejects_oversized_or_blank_plan_text():
    tool = make_tool()
    payload = encode_resume_envelope(
        plan=make_plan(tool),
        organization_id=ORGANIZATION_ID,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
    )
    payload["plan"]["steps"][0]["purpose"] = " " * 501
    with pytest.raises(ResumeContractError, match="PLAN_STEP_TEXT_INVALID"):
        restore_resume_envelope(
            payload,
            current_tools=[tool],
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
            actor_role="manager",
        )

    payload = encode_resume_envelope(
        plan=make_plan(tool),
        organization_id=ORGANIZATION_ID,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
    )
    payload["plan"]["goal"] = ""
    with pytest.raises(ResumeContractError, match="PLAN_TEXT_INVALID"):
        restore_resume_envelope(
            payload,
            current_tools=[tool],
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
            actor_role="manager",
        )


def test_restore_rejects_respond_tool_references():
    tool = make_tool()
    plan = make_plan(tool)
    bound_tool_step = replace(plan.steps[0], arguments={"employee_id": "E-100"})
    plan = ExecutionPlan(
        plan_id=plan.plan_id,
        goal=plan.goal,
        steps=(bound_tool_step, plan.steps[1]),
        final_response_instructions=plan.final_response_instructions,
    )
    payload = encode_resume_envelope(
        plan=plan,
        organization_id=ORGANIZATION_ID,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
    )
    payload["plan"]["steps"][1]["tool_version"] = "1.0.0"
    with pytest.raises(ResumeContractError, match="RESPOND_STEP_INVALID"):
        restore_resume_envelope(
            payload,
            current_tools=[tool],
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
            actor_role="manager",
        )


def test_restore_rejects_self_referential_dependency():
    tool = make_tool()
    payload = encode_resume_envelope(
        plan=make_plan(tool),
        organization_id=ORGANIZATION_ID,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
    )
    payload["plan"]["steps"][0]["depends_on"] = ["step_1"]
    with pytest.raises(ResumeContractError, match="PLAN_DEPENDENCY_INVALID"):
        restore_resume_envelope(
            payload,
            current_tools=[tool],
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
            actor_role="manager",
        )


def test_restore_rejects_malformed_binding_objects():
    tool = make_tool()
    payload = encode_resume_envelope(
        plan=make_plan(tool),
        organization_id=ORGANIZATION_ID,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
    )
    payload["plan"]["steps"][0]["bindings"] = [{"unexpected": "field"}]
    with pytest.raises(ResumeContractError, match="RESUME_BINDING_INVALID"):
        restore_resume_envelope(
            payload,
            current_tools=[tool],
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
            actor_role="manager",
        )


def test_encoder_rejects_success_result_that_violates_output_schema():
    tool = make_tool()
    invalid_result = ToolExecutionResult(
        request_id=REQUEST_ID,
        status=ExecutionStatus.SUCCEEDED,
        result={"unexpected": True},
    )
    with pytest.raises(ResumeContractError, match="COMPLETED_RESULT_SCHEMA_INVALID"):
        encode_resume_envelope(
            plan=make_plan(tool),
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
            completed_results=(("step_1", invalid_result),),
        )


def test_encoder_rejects_disabled_or_cross_tenant_plan_tools():
    disabled_tool = make_tool().model_copy(update={"enabled": False})
    with pytest.raises(ResumeContractError, match="TOOL_SCOPE_OR_ENABLEMENT_INVALID"):
        encode_resume_envelope(
            plan=make_plan(disabled_tool),
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
        )

    cross_tenant_tool = make_tool(organization_id=uuid4())
    with pytest.raises(ResumeContractError, match="TOOL_SCOPE_OR_ENABLEMENT_INVALID"):
        encode_resume_envelope(
            plan=make_plan(cross_tenant_tool),
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
        )

def test_restore_accepts_only_the_reserved_response_step_id_for_respond_kind():
    tool = make_tool()
    payload = encode_resume_envelope(
        plan=make_plan(tool),
        organization_id=ORGANIZATION_ID,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
    )
    payload["plan"]["steps"][-1]["step_id"] = "respond"
    restored_plan, _ = restore_resume_envelope(
        payload,
        current_tools=[tool],
        organization_id=ORGANIZATION_ID,
        actor_id=ACTOR_ID,
        request_id=REQUEST_ID,
        actor_role="manager",
    )
    assert restored_plan.steps[-1].kind == "respond"
    assert restored_plan.steps[-1].step_id == "respond"

    payload["plan"]["steps"][-1]["step_id"] = "arbitrary-response"
    with pytest.raises(ResumeContractError, match="PLAN_STEP_ID_INVALID"):
        restore_resume_envelope(
            payload,
            current_tools=[tool],
            organization_id=ORGANIZATION_ID,
            actor_id=ACTOR_ID,
            request_id=REQUEST_ID,
            actor_role="manager",
        )
