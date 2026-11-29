from dataclasses import replace
from uuid import uuid4

import pytest

from dang.core.agent import AgentCore
from dang.guardrails.engine import GuardedStep, GuardrailDecision
from dang.knowledge.contracts import KnowledgeHit, KnowledgeRetrievalError, KnowledgeSearchResult
from dang.planner.planner import ArgumentBinding, ExecutionPlan, PlannedStep
from dang.tools.contracts import (
    ExecutionStatus,
    RiskLevel,
    ToolDefinition,
    ToolExecutionResult,
    TrustedExecutionContext,
)


class CatalogFake:
    def __init__(self, tools):
        self.tools = tools
        self.calls = []

    async def list_available(self, organization_id):
        self.calls.append(organization_id)
        return self.tools


class KnowledgeSearchFake:
    def __init__(self, result):
        self.result = result
        self.calls = []

    async def search(self, **kwargs):
        self.calls.append(kwargs)
        return self.result


class PlannerFake:
    def __init__(self, plan):
        self.plan_result = plan
        self.calls = []

    async def plan(self, **kwargs):
        self.calls.append(kwargs)
        return self.plan_result


class GuardrailsFake:
    def __init__(self, decision=None, error=None):
        self.decision = decision
        self.error = error
        self.calls = []

    async def evaluate_plan(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.decision


class DispatcherFake:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    async def dispatch(self, request, context):
        self.calls.append((request, context))
        return self.results.pop(0)


class ResponderFake:
    def __init__(self):
        self.calls = []

    async def generate(self, **kwargs):
        self.calls.append(kwargs)
        return "پاسخ نهایی"


def make_tool():
    return ToolDefinition(
        tool_id="hr.lookup",
        version="1.0.0",
        description="Look up HR information",
        organization_id=None,
        enabled=True,
        allowed_roles={"owner", "manager"},
        risk_level=RiskLevel.LOW,
        approval_required=False,
        workflow_id="workflow-1",
        input_schema={
            "type": "object",
            "properties": {"employee_id": {"type": "string"}},
            "required": ["employee_id"],
            "additionalProperties": False,
        },
    )


def make_context(*, permissions=None):
    return TrustedExecutionContext(
        request_id=uuid4(),
        trace_id=uuid4(),
        organization_id=uuid4(),
        user_id=uuid4(),
        role="manager",
        permissions=(
            {"tool:hr.lookup:execute"} if permissions is None else permissions
        ),
    )


def make_plan(tool=None, *, step_count=1):
    steps = tuple(
        PlannedStep(
            step_id=f"step_{index + 1}",
            kind="tool",
            purpose="Look up employee record",
            arguments={"employee_id": f"E-{index + 1}"},
            depends_on=(f"step_{index}",) if index else (),
            tool=tool,
            risk_level=RiskLevel.LOW,
            approval_required=False,
        )
        for index in range(step_count)
    )
    return ExecutionPlan(
        plan_id=uuid4(),
        goal="Look up HR records",
        steps=steps,
        final_response_instructions="Summarize verified records",
    )


def allowed_decision(plan):
    return GuardrailDecision(
        plan_id=plan.plan_id,
        status="allowed",
        steps=tuple(
            GuardedStep(step.step_id, step.tool.tool_id if step.tool else None, False)
            for step in plan.steps
        ),
    )


@pytest.mark.asyncio
async def test_core_plans_authorizes_executes_and_synthesizes_final_answer():
    definition = make_tool()
    plan = make_plan(definition)
    context = make_context()
    catalog = CatalogFake([definition])
    planner = PlannerFake(plan)
    guardrails = GuardrailsFake(allowed_decision(plan))
    dispatcher = DispatcherFake([
        ToolExecutionResult(
            request_id=context.request_id,
            status=ExecutionStatus.SUCCEEDED,
            result={"employee_id": "E-1", "department": "Finance"},
        )
    ])
    responder = ResponderFake()
    core = AgentCore(
        tool_registry=catalog,
        planner=planner,
        guardrails=guardrails,
        dispatcher=dispatcher,
        responder=responder,
    )

    result = await core.handle(
        user_request="Find employee E-1",
        context=context,
        language="fa",
        knowledge_context="Company HR policy",
    )

    assert result.status == "completed"
    assert result.response == "پاسخ نهایی"
    assert len(dispatcher.calls) == 1
    assert len(responder.calls) == 1
    assert responder.calls[0]["execution_results"][0]["status"] == "succeeded"
    assert planner.calls[0]["knowledge_context"] == "Company HR policy"
    assert dispatcher.calls[0][0].idempotency_key

    planning_usage = planner.calls[0]["usage_context"]
    response_usage = responder.calls[0]["usage_context"]
    assert planning_usage.organization_id == context.organization_id
    assert planning_usage.user_id == context.user_id
    assert planning_usage.request_id == context.request_id
    assert planning_usage.call_purpose == "planning"
    assert response_usage.organization_id == context.organization_id
    assert response_usage.user_id == context.user_id
    assert response_usage.request_id == context.request_id
    assert response_usage.call_purpose == "final_response"
    assert planning_usage.call_id != response_usage.call_id
    assert planner.calls[0]["usage_events"] is responder.calls[0]["usage_events"]
    assert "access_token" not in planner.calls[0]
    assert "access_token" not in responder.calls[0]


@pytest.mark.asyncio
async def test_core_rejects_cross_tenant_knowledge_hits_before_planning():
    definition = make_tool()
    context = make_context()
    foreign_hit = KnowledgeHit(
        organization_id=uuid4(),
        chunk_id=uuid4(),
        document_id=uuid4(),
        content="Confidential information from another organization.",
        score=0.99,
    )
    knowledge = KnowledgeSearchFake(
        KnowledgeSearchResult(hits=(foreign_hit,), degraded_sources=())
    )
    planner = PlannerFake(make_plan(definition))
    dispatcher = DispatcherFake([])
    responder = ResponderFake()
    core = AgentCore(
        tool_registry=CatalogFake([definition]),
        planner=planner,
        guardrails=GuardrailsFake(),
        dispatcher=dispatcher,
        responder=responder,
        knowledge_search=knowledge,
    )

    with pytest.raises(KnowledgeRetrievalError, match="outside the active organization"):
        await core.handle(
            user_request="Find company information",
            context=context,
            language="en",
        )

    assert planner.calls == []
    assert dispatcher.calls == []
    assert responder.calls == []


@pytest.mark.asyncio
async def test_core_retrieves_tenant_knowledge_and_derives_tool_permission_from_role():
    definition = make_tool()
    plan = make_plan(definition)
    context = make_context(permissions=set())
    chunk_id, document_id = uuid4(), uuid4()
    knowledge = KnowledgeSearchFake(
        KnowledgeSearchResult(
            hits=(
                KnowledgeHit(
                    organization_id=context.organization_id,
                    chunk_id=chunk_id,
                    document_id=document_id,
                    content="Leave policy: 20 days.",
                    score=0.92,
                    metadata={},
                ),
            ),
            degraded_sources=(),
        )
    )
    dispatcher = DispatcherFake([
        ToolExecutionResult(
            request_id=context.request_id,
            status=ExecutionStatus.SUCCEEDED,
            result={"employee_id": "E-1"},
        )
    ])
    planner = PlannerFake(plan)
    core = AgentCore(
        tool_registry=CatalogFake([definition]),
        planner=planner,
        guardrails=GuardrailsFake(allowed_decision(plan)),
        dispatcher=dispatcher,
        responder=ResponderFake(),
        knowledge_search=knowledge,
    )
    result = await core.handle(
        user_request="Find leave policy",
        context=context,
        language="en",
        access_token="user-token",
    )
    assert knowledge.calls[0]["organization_id"] == context.organization_id
    assert knowledge.calls[0]["access_token"] == "user-token"
    assert "20 days" in planner.calls[0]["knowledge_context"]
    assert f"Document {document_id}" in planner.calls[0]["knowledge_context"]
    assert f"Chunk {chunk_id}" in planner.calls[0]["knowledge_context"]
    assert len(result.knowledge_sources) == 1
    assert result.knowledge_sources[0].document_id == document_id
    assert result.knowledge_sources[0].chunk_id == chunk_id
    assert result.knowledge_sources[0].score == 0.92
    assert "tool:hr.lookup:execute" in dispatcher.calls[0][1].permissions


@pytest.mark.asyncio
async def test_core_resolves_dependent_step_arguments_from_verified_prior_result():
    definition = make_tool()
    plan = ExecutionPlan(
        plan_id=uuid4(),
        goal="Look up employee data",
        steps=(
            PlannedStep(
                step_id="step_1",
                kind="tool",
                purpose="Find employee",
                arguments={"employee_id": "E-100"},
                depends_on=(),
                tool=definition,
                risk_level=RiskLevel.LOW,
                approval_required=False,
            ),
            PlannedStep(
                step_id="step_2",
                kind="tool",
                purpose="Use the returned employee ID",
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
                ),
            ),
        ),
        final_response_instructions="Summarize results",
    )
    context = make_context()
    dispatcher = DispatcherFake([
        ToolExecutionResult(
            request_id=context.request_id,
            status=ExecutionStatus.SUCCEEDED,
            result={"employee_id": "E-999"},
        ),
        ToolExecutionResult(
            request_id=context.request_id,
            status=ExecutionStatus.SUCCEEDED,
            result={"employee_id": "E-999", "department": "Finance"},
        ),
    ])
    core = AgentCore(
        tool_registry=CatalogFake([definition]),
        planner=PlannerFake(plan),
        guardrails=GuardrailsFake(allowed_decision(plan)),
        dispatcher=dispatcher,
        responder=ResponderFake(),
    )
    result = await core.handle(
        user_request="Find employee and look up their record",
        context=context,
        language="en",
    )
    assert result.status == "completed"
    assert dispatcher.calls[1][0].arguments["employee_id"] == "E-999"
    assert dispatcher.calls[0][0].idempotency_key != dispatcher.calls[1][0].idempotency_key


@pytest.mark.asyncio
async def test_identical_tool_steps_receive_distinct_idempotency_keys():
    definition = make_tool()
    plan = make_plan(definition, step_count=2)
    plan = replace(
        plan,
        steps=(
            plan.steps[0],
            replace(plan.steps[1], arguments=plan.steps[0].arguments),
        ),
    )
    context = make_context()
    dispatcher = DispatcherFake(
        [
            ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.SUCCEEDED,
                result={"employee_id": "E-1"},
            ),
            ToolExecutionResult(
                request_id=context.request_id,
                status=ExecutionStatus.SUCCEEDED,
                result={"employee_id": "E-1"},
            ),
        ]
    )
    core = AgentCore(
        tool_registry=CatalogFake([definition]),
        planner=PlannerFake(plan),
        guardrails=GuardrailsFake(allowed_decision(plan)),
        dispatcher=dispatcher,
        responder=ResponderFake(),
    )

    result = await core.handle(
        user_request="Run the same lookup twice as separate steps",
        context=context,
        language="en",
    )

    assert result.status == "completed"
    assert len(dispatcher.calls) == 2
    assert dispatcher.calls[0][0].arguments == dispatcher.calls[1][0].arguments
    assert (
        dispatcher.calls[0][0].idempotency_key
        != dispatcher.calls[1][0].idempotency_key
    )


@pytest.mark.asyncio
async def test_core_stops_when_binding_source_value_is_missing():
    definition = make_tool()
    plan = ExecutionPlan(
        plan_id=uuid4(),
        goal="Look up employee data",
        steps=(
            PlannedStep(
                step_id="step_1",
                kind="tool",
                purpose="Find employee",
                arguments={"employee_id": "E-100"},
                depends_on=(),
                tool=definition,
                risk_level=RiskLevel.LOW,
                approval_required=False,
            ),
            PlannedStep(
                step_id="step_2",
                kind="tool",
                purpose="Use the returned employee ID",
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
                ),
            ),
        ),
        final_response_instructions="Summarize results",
    )
    context = make_context()
    dispatcher = DispatcherFake([
        ToolExecutionResult(
            request_id=context.request_id,
            status=ExecutionStatus.SUCCEEDED,
            result={"department": "Finance"},
        )
    ])
    core = AgentCore(
        tool_registry=CatalogFake([definition]),
        planner=PlannerFake(plan),
        guardrails=GuardrailsFake(allowed_decision(plan)),
        dispatcher=dispatcher,
        responder=ResponderFake(),
    )
    result = await core.handle(
        user_request="Find employee and look up their record",
        context=context,
        language="en",
    )
    assert result.status == "failed"
    assert result.error_code == "ARGUMENT_BINDING_FAILED"
    assert len(dispatcher.calls) == 1


@pytest.mark.asyncio
async def test_core_stops_on_approval_and_does_not_execute_later_steps():
    definition = make_tool()
    plan = make_plan(definition, step_count=2)
    context = make_context()
    dispatcher = DispatcherFake([
        ToolExecutionResult(
            request_id=context.request_id,
            status=ExecutionStatus.AWAITING_APPROVAL,
            error_code="APPROVAL_REQUIRED",
            approval_id=uuid4(),
        )
    ])
    responder = ResponderFake()
    core = AgentCore(
        tool_registry=CatalogFake([definition]),
        planner=PlannerFake(plan),
        guardrails=GuardrailsFake(allowed_decision(plan)),
        dispatcher=dispatcher,
        responder=responder,
    )
    result = await core.handle(
        user_request="Perform HR actions",
        context=context,
        language="en",
    )
    assert result.status == "awaiting_approval"
    assert len(dispatcher.calls) == 1
    assert responder.calls == []


@pytest.mark.asyncio
async def test_core_rejects_tool_result_with_different_request_id():
    definition = make_tool()
    plan = make_plan(definition, step_count=2)
    context = make_context()
    dispatcher = DispatcherFake([
        ToolExecutionResult(
            request_id=uuid4(),
            status=ExecutionStatus.SUCCEEDED,
            result={"employee_id": "E-100"},
        )
    ])
    core = AgentCore(
        tool_registry=CatalogFake([definition]),
        planner=PlannerFake(plan),
        guardrails=GuardrailsFake(allowed_decision(plan)),
        dispatcher=dispatcher,
        responder=ResponderFake(),
    )

    result = await core.handle(
        user_request="Perform HR actions",
        context=context,
        language="en",
    )

    assert result.status == "failed"
    assert result.error_code == "TOOL_RESULT_REQUEST_ID_MISMATCH"
    assert result.step_results == ()
    assert len(dispatcher.calls) == 1


@pytest.mark.asyncio
async def test_core_rejects_approval_result_without_approval_reference():
    definition = make_tool()
    plan = make_plan(definition, step_count=2)
    context = make_context()
    dispatcher = DispatcherFake([
        ToolExecutionResult(
            request_id=context.request_id,
            status=ExecutionStatus.AWAITING_APPROVAL,
            error_code="APPROVAL_REQUIRED",
        )
    ])
    core = AgentCore(
        tool_registry=CatalogFake([definition]),
        planner=PlannerFake(plan),
        guardrails=GuardrailsFake(allowed_decision(plan)),
        dispatcher=dispatcher,
        responder=ResponderFake(),
    )

    result = await core.handle(
        user_request="Perform HR actions",
        context=context,
        language="en",
    )

    assert result.status == "failed"
    assert result.error_code == "APPROVAL_REFERENCE_MISSING"
    assert result.step_results == ()
    assert len(dispatcher.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "expected_error"),
    [
        (None, "EXECUTOR_OUTPUT_MISSING"),
        ({"employee_id": 123}, "EXECUTOR_OUTPUT_SCHEMA_MISMATCH"),
    ],
)
async def test_core_quarantines_success_with_untrusted_output_before_dependents(
    payload, expected_error
):
    definition = make_tool().model_copy(
        update={
            "output_schema": {
                "type": "object",
                "properties": {"employee_id": {"type": "string"}},
                "required": ["employee_id"],
                "additionalProperties": False,
            }
        }
    )
    plan = make_plan(definition, step_count=2)
    context = make_context()
    dispatcher = DispatcherFake([
        ToolExecutionResult(
            request_id=context.request_id,
            status=ExecutionStatus.SUCCEEDED,
            result=payload,
        )
    ])
    responder = ResponderFake()
    core = AgentCore(
        tool_registry=CatalogFake([definition]),
        planner=PlannerFake(plan),
        guardrails=GuardrailsFake(allowed_decision(plan)),
        dispatcher=dispatcher,
        responder=responder,
    )

    result = await core.handle(
        user_request="Look up employee and then continue",
        context=context,
        language="en",
    )

    assert result.status == "in_progress"
    assert result.error_code is None
    assert len(result.step_results) == 1
    assert result.step_results[0][1].status == ExecutionStatus.ACCEPTED
    assert result.step_results[0][1].error_code == expected_error
    assert result.step_results[0][1].result is None
    assert len(dispatcher.calls) == 1
    assert responder.calls == []


@pytest.mark.asyncio
async def test_core_stops_on_executor_failure_and_never_runs_dependents():
    definition = make_tool()
    plan = make_plan(definition, step_count=2)
    context = make_context()
    dispatcher = DispatcherFake([
        ToolExecutionResult(
            request_id=context.request_id,
            status=ExecutionStatus.FAILED,
            error_code="EXECUTOR_FAILURE",
        )
    ])
    core = AgentCore(
        tool_registry=CatalogFake([definition]),
        planner=PlannerFake(plan),
        guardrails=GuardrailsFake(allowed_decision(plan)),
        dispatcher=dispatcher,
        responder=ResponderFake(),
    )
    result = await core.handle(
        user_request="Perform HR actions",
        context=context,
        language="en",
    )
    assert result.status == "failed"
    assert len(dispatcher.calls) == 1





@pytest.mark.asyncio
async def test_core_rejects_guardrails_that_downgrade_mandatory_tool_approval():
    definition = make_tool().model_copy(
        update={"risk_level": RiskLevel.HIGH, "approval_required": False}
    )
    plan = make_plan(definition)
    context = make_context()
    dispatcher = DispatcherFake([])
    core = AgentCore(
        tool_registry=CatalogFake([definition]),
        planner=PlannerFake(plan),
        guardrails=GuardrailsFake(allowed_decision(plan)),
        dispatcher=dispatcher,
        responder=ResponderFake(),
    )

    from dang.guardrails.engine import GuardrailDenied

    with pytest.raises(GuardrailDenied, match="cannot downgrade"):
        await core.handle(
            user_request="Perform a high-risk operation",
            context=context,
            language="en",
        )

    assert dispatcher.calls == []


@pytest.mark.asyncio
async def test_core_rejects_guardrail_decision_for_a_different_plan():
    definition = make_tool()
    plan = make_plan(definition)
    context = make_context()
    decision = replace(allowed_decision(plan), plan_id=uuid4())
    dispatcher = DispatcherFake([])
    core = AgentCore(
        tool_registry=CatalogFake([definition]),
        planner=PlannerFake(plan),
        guardrails=GuardrailsFake(decision),
        dispatcher=dispatcher,
        responder=ResponderFake(),
    )

    from dang.guardrails.engine import GuardrailDenied

    with pytest.raises(GuardrailDenied, match="does not belong"):
        await core.handle(
            user_request="Do something",
            context=context,
            language="en",
        )
    assert dispatcher.calls == []


@pytest.mark.asyncio
async def test_core_rejects_guardrail_decision_with_mismatched_step_identity():
    definition = make_tool()
    plan = make_plan(definition)
    context = make_context()
    decision = allowed_decision(plan)
    decision = replace(
        decision,
        steps=(replace(decision.steps[0], step_id="step_other"),),
    )
    dispatcher = DispatcherFake([])
    core = AgentCore(
        tool_registry=CatalogFake([definition]),
        planner=PlannerFake(plan),
        guardrails=GuardrailsFake(decision),
        dispatcher=dispatcher,
        responder=ResponderFake(),
    )

    from dang.guardrails.engine import GuardrailDenied

    with pytest.raises(GuardrailDenied, match="does not match"):
        await core.handle(
            user_request="Do something",
            context=context,
            language="en",
        )
    assert dispatcher.calls == []


@pytest.mark.asyncio
async def test_core_does_not_dispatch_when_guardrails_deny():
    definition = make_tool()
    plan = make_plan(definition)
    context = make_context()
    dispatcher = DispatcherFake([])
    core = AgentCore(
        tool_registry=CatalogFake([definition]),
        planner=PlannerFake(plan),
        guardrails=GuardrailsFake(error=RuntimeError("denied")),
        dispatcher=dispatcher,
        responder=ResponderFake(),
    )
    with pytest.raises(RuntimeError, match="denied"):
        await core.handle(
            user_request="Do something",
            context=context,
            language="en",
        )
    assert dispatcher.calls == []


@pytest.mark.asyncio
async def test_core_can_answer_without_executing_tools():
    response_step = PlannedStep(
        step_id="step_1",
        kind="respond",
        purpose="Explain RAG",
        arguments={},
        depends_on=(),
        tool=None,
        risk_level=RiskLevel.LOW,
        approval_required=False,
    )
    plan = ExecutionPlan(
        plan_id=uuid4(),
        goal="Explain RAG",
        steps=(response_step,),
        final_response_instructions="Explain clearly",
    )
    responder = ResponderFake()
    core = AgentCore(
        tool_registry=CatalogFake([]),
        planner=PlannerFake(plan),
        guardrails=GuardrailsFake(allowed_decision(plan)),
        dispatcher=DispatcherFake([]),
        responder=responder,
    )
    result = await core.handle(
        user_request="What is RAG?",
        context=make_context(),
        language="en",
    )
    assert result.status == "completed"
    assert result.response == "پاسخ نهایی"
    assert responder.calls[0]["execution_results"] == []
