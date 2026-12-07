import json

import pytest

from dang.planner.planner import Planner, PlanningError
from dang.providers.contracts import GenerationResponse
from dang.providers.routing import ModelRoutingPolicy
from dang.tools.contracts import RiskLevel, ToolDefinition


class RouterFake:
    def __init__(self, content):
        self.content = content
        self.requests = []

    async def generate(self, *, request, policy):
        self.requests.append((request, policy))
        return GenerationResponse(
            content=self.content,
            provider_id="fake",
            model_id="planner",
        )


def tool_definition(
    *,
    tool_id="hr.lookup",
    risk=RiskLevel.LOW,
    approval=False,
    allowed_roles=None,
    enabled=True,
):
    return ToolDefinition(
        tool_id=tool_id,
        version="1.0.0",
        description="Look up an HR policy",
        organization_id=None,
        enabled=enabled,
        allowed_roles=allowed_roles or {"owner", "admin", "manager"},
        risk_level=risk,
        approval_required=approval,
        execution_target_ref="local.internal.workflow",
        input_schema={
            "type": "object",
            "properties": {"employee_id": {"type": "string", "minLength": 1}},
            "required": ["employee_id"],
            "additionalProperties": False,
        },
    )


def payload(*, tool_id="hr.lookup", arguments=None, kind="tool"):
    return {
        "goal": "Look up the requested HR policy",
        "final_response_instructions": "Summarize only verified results.",
        "steps": [{
            "step_id": "step_1",
            "kind": kind,
            "purpose": "Retrieve the policy",
            "tool_id": tool_id if kind == "tool" else None,
            "arguments": arguments if arguments is not None else {"employee_id": "E-100"},
            "depends_on": [],
        }],
    }


@pytest.mark.asyncio
async def test_planner_returns_registered_tool_and_inherits_risk_and_approval():
    definition = tool_definition(risk=RiskLevel.HIGH, approval=False)
    router = RouterFake(json.dumps(payload()))
    planner = Planner(
        model_router=router,
        routing_policy=ModelRoutingPolicy(require_local=True, allow_cloud=False),
    )
    plan = await planner.plan(
        user_request="Find the HR policy for employee E-100",
        tools=[definition],
        role="manager",
        language="en",
    )
    step = plan.steps[0]
    assert step.tool == definition
    assert step.risk_level == RiskLevel.HIGH
    assert step.approval_required is True
    assert router.requests[0][0].temperature == 0
    assert router.requests[0][0].response_schema is not None
    assert "internal-workflow-ref" not in router.requests[0][0].messages[1].content


@pytest.mark.asyncio
async def test_planner_rejects_model_invented_tool_ids():
    router = RouterFake(json.dumps(payload(tool_id="admin.delete_everything")))
    planner = Planner(model_router=router, routing_policy=ModelRoutingPolicy())
    with pytest.raises(PlanningError, match="not available"):
        await planner.plan(
            user_request="Do something",
            tools=[tool_definition()],
            role="manager",
            language="en",
        )


@pytest.mark.asyncio
async def test_planner_rejects_arguments_outside_registered_json_schema():
    router = RouterFake(json.dumps(payload(arguments={"employee_id": "E-100", "admin": True})))
    planner = Planner(model_router=router, routing_policy=ModelRoutingPolicy())
    with pytest.raises(PlanningError, match="arguments or bindings"):
        await planner.plan(
            user_request="Look up policy",
            tools=[tool_definition()],
            role="manager",
            language="en",
        )


@pytest.mark.asyncio
async def test_planner_does_not_offer_disabled_or_role_forbidden_tools():
    router = RouterFake(json.dumps(payload()))
    forbidden = tool_definition(tool_id="hr.lookup", allowed_roles={"owner"})
    disabled = tool_definition(enabled=False)
    planner = Planner(model_router=router, routing_policy=ModelRoutingPolicy())
    with pytest.raises(PlanningError, match="not available"):
        await planner.plan(
            user_request="Look up policy",
            tools=[forbidden, disabled],
            role="manager",
            language="en",
        )


@pytest.mark.asyncio
async def test_planner_rejects_invalid_dependencies_and_non_final_respond_step():
    invalid_dependencies = payload()
    invalid_dependencies["steps"][0]["depends_on"] = ["step_2"]
    router = RouterFake(json.dumps(invalid_dependencies))
    planner = Planner(model_router=router, routing_policy=ModelRoutingPolicy())
    with pytest.raises(PlanningError, match="earlier steps"):
        await planner.plan(
            user_request="Look up policy",
            tools=[tool_definition()],
            role="manager",
            language="en",
        )

    two_steps = payload()
    two_steps["steps"].append({
        "step_id": "step_2",
        "kind": "tool",
        "purpose": "Second action",
        "tool_id": "hr.lookup",
        "arguments": {"employee_id": "E-100"},
        "depends_on": [],
    })
    two_steps["steps"][0]["kind"] = "respond"
    two_steps["steps"][0]["tool_id"] = None
    two_steps["steps"][0]["arguments"] = {}
    router = RouterFake(json.dumps(two_steps))
    planner = Planner(model_router=router, routing_policy=ModelRoutingPolicy())
    with pytest.raises(PlanningError, match="final step"):
        await planner.plan(
            user_request="Look up policy",
            tools=[tool_definition()],
            role="manager",
            language="en",
        )


@pytest.mark.asyncio
async def test_planner_supports_a_safe_response_without_tools():
    response = payload(kind="respond")
    response["steps"][0]["arguments"] = {}
    router = RouterFake(json.dumps(response))
    planner = Planner(model_router=router, routing_policy=ModelRoutingPolicy())
    plan = await planner.plan(
        user_request="Explain what RAG means",
        tools=[],
        role="viewer",
        language="fa",
    )
    assert plan.steps[0].kind == "respond"
    assert plan.steps[0].tool is None


@pytest.mark.asyncio
async def test_planner_accepts_only_explicit_prior_step_bindings():
    two_steps = payload()
    two_steps["steps"].append({
        "step_id": "step_2",
        "kind": "tool",
        "purpose": "Use the employee ID returned by step one",
        "tool_id": "hr.lookup",
        "arguments": {"employee_id": "placeholder"},
        "depends_on": ["step_1"],
        "bindings": [{
            "target_pointer": "/employee_id",
            "source_step_id": "step_1",
            "source_pointer": "/employee_id",
        }],
    })
    router = RouterFake(json.dumps(two_steps))
    planner = Planner(model_router=router, routing_policy=ModelRoutingPolicy())
    plan = await planner.plan(
        user_request="Find the employee and then look up their HR record",
        tools=[tool_definition()],
        role="manager",
        language="en",
    )
    assert plan.steps[1].bindings[0].source_step_id == "step_1"


@pytest.mark.asyncio
async def test_planner_rejects_bindings_without_dependency_or_valid_target():
    two_steps = payload()
    two_steps["steps"].append({
        "step_id": "step_2",
        "kind": "tool",
        "purpose": "Use previous output",
        "tool_id": "hr.lookup",
        "arguments": {"employee_id": "placeholder"},
        "depends_on": [],
        "bindings": [{
            "target_pointer": "/employee_id",
            "source_step_id": "step_1",
            "source_pointer": "/employee_id",
        }],
    })
    router = RouterFake(json.dumps(two_steps))
    planner = Planner(model_router=router, routing_policy=ModelRoutingPolicy())
    with pytest.raises(PlanningError, match="explicit step dependency"):
        await planner.plan(
            user_request="Chain two steps",
            tools=[tool_definition()],
            role="manager",
            language="en",
        )
