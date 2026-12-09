from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from dang.tools.contracts import ExecutionStatus, ToolExecutionResult
from dang.workflows.definitions import WorkflowNode
from dang.workflows.execution import (
    WorkflowExecutionContext,
    WorkflowNodeExecutionError,
    WorkflowNodeExecutor,
)


def execution_context(*, actor_user_id=None):
    return WorkflowExecutionContext(
        organization_id=uuid4(),
        workflow_run_id=uuid4(),
        node_id="step_one",
        actor_user_id=actor_user_id if actor_user_id is not None else uuid4(),
        actor_role="operator",
        request_id=uuid4(),
        trace_id=uuid4(),
        input_data={"order": {"status": "paid", "total": 42}, "message": "Summarize order"},
        step_outputs={"previous": {"value": "ready"}},
    )


class IdentityProviderFake:
    def __init__(self, *, role="operator", active=True):
        self.role = role
        self.active = active
        self.calls = []

    async def resolve_active_membership(self, *, organization_id, user_id):
        from dang.integrations.supabase_identity import IdentityAuthorizationError

        self.calls.append((organization_id, user_id))
        if not self.active:
            raise IdentityAuthorizationError("membership revoked")
        return SimpleNamespace(organization_id=organization_id, user_id=user_id, role=self.role)


def executor_for(agent_core):
    return WorkflowNodeExecutor(agent_core, identity_provider=IdentityProviderFake())


class AgentCoreFake:
    def __init__(self, *, agent_result=None, operation_result=None):
        self.agent_result = agent_result
        self.operation_result = operation_result
        self.durable_harness_configured = True
        self.handle_calls = []
        self.operation_calls = []

    async def handle(self, **kwargs):
        self.handle_calls.append(kwargs)
        return self.agent_result

    async def accept_operation(self, *, request, context):
        self.operation_calls.append((request, context))
        return self.operation_result


def test_transform_resolves_only_declared_input_and_prior_step_references():
    node = WorkflowNode.model_validate(
        {
            "node_id": "map",
            "kind": "transform",
            "config": {
                "mapping": {
                    "order_status": {"$ref": "input.order.status"},
                    "prior_value": {"$ref": "steps.previous.value"},
                }
            },
        }
    )

    result = __import__("asyncio").run(
        WorkflowNodeExecutor().execute(node, execution_context())
    )

    assert result.status == "completed"
    assert result.output == {"order_status": "paid", "prior_value": "ready"}
    assert len(result.output_digest) == 64


def test_condition_uses_allowlisted_typed_comparison():
    node = WorkflowNode.model_validate(
        {
            "node_id": "check",
            "kind": "condition",
            "config": {
                "operator": "gt",
                "left": {"$ref": "input.order.total"},
                "right": 40,
            },
        }
    )

    result = __import__("asyncio").run(
        WorkflowNodeExecutor().execute(node, execution_context())
    )

    assert result.output == {"matched": True, "not_matched": False}


def test_wait_node_returns_a_durable_resume_deadline():
    node = WorkflowNode.model_validate(
        {"node_id": "wait", "kind": "wait", "config": {"delay_seconds": 30}}
    )

    result = __import__("asyncio").run(
        WorkflowNodeExecutor().execute(node, execution_context())
    )
    assert result.status == "waiting"
    assert result.resume_at is not None
    assert result.resume_at.tzinfo is not None
    assert result.output["resume_at"] == result.resume_at.isoformat()


def test_terminal_failure_is_a_typed_failure():
    node = WorkflowNode.model_validate(
        {"node_id": "finish", "kind": "terminal", "config": {"outcome": "failure"}}
    )

    result = __import__("asyncio").run(
        WorkflowNodeExecutor().execute(node, execution_context())
    )

    assert result.status == "failed"
    assert result.error_code == "WORKFLOW_TERMINAL_FAILURE"


@pytest.mark.asyncio
async def test_agent_run_uses_existing_agent_core_with_trusted_context():
    agent_result = SimpleNamespace(
        status="completed",
        response="Order summary",
        plan=SimpleNamespace(plan_id=uuid4()),
        harness_snapshot=SimpleNamespace(run_id=uuid4()),
        error_code=None,
    )
    agent_core = AgentCoreFake(agent_result=agent_result)
    node = WorkflowNode.model_validate(
        {
            "node_id": "summarize",
            "kind": "agent.run",
            "config": {
                "agent_key": "default",
                "input_mapping": {
                    "message": {"$ref": "input.message"},
                    "language": "en",
                },
            },
        }
    )
    context = execution_context()

    result = await executor_for(agent_core).execute(node, context)

    assert result.status == "completed"
    assert result.output["response"] == "Order summary"
    assert result.output_ref.startswith("agent_run:")
    call = agent_core.handle_calls[0]
    assert call["user_request"] == "Summarize order"
    assert call["context"].organization_id == context.organization_id
    assert call["context"].user_id == context.actor_user_id
    assert call["access_token"] is None


@pytest.mark.asyncio
async def test_tool_execute_uses_existing_durable_operation_acceptance():
    operation_id = uuid4()
    agent_core = AgentCoreFake(
        operation_result=ToolExecutionResult(
            request_id=uuid4(),
            status=ExecutionStatus.ACCEPTED,
            operation_id=operation_id,
        )
    )
    node = WorkflowNode.model_validate(
        {
            "node_id": "update_inventory",
            "kind": "tool.execute",
            "config": {
                "tool_id": "inventory.update",
                "input_mapping": {
                    "tool_version": "1",
                    "arguments": {"sku": {"$ref": "input.order.status"}},
                },
            },
        }
    )
    context = execution_context()

    first = await executor_for(agent_core).execute(node, context)
    second = await executor_for(agent_core).execute(node, context)

    assert first.status == "waiting"
    assert first.output_ref == f"operation:{operation_id}"
    assert first.output_digest == second.output_digest
    first_request, trusted_context = agent_core.operation_calls[0]
    second_request, _ = agent_core.operation_calls[1]
    assert first_request.idempotency_key == second_request.idempotency_key
    assert first_request.idempotency_key != ""
    assert first_request.tool_id == "inventory.update"
    assert trusted_context.organization_id == context.organization_id
    assert trusted_context.user_id == context.actor_user_id


@pytest.mark.asyncio
async def test_agent_and_tool_nodes_fail_closed_without_actor_identity():
    agent_core = AgentCoreFake()
    node = WorkflowNode.model_validate(
        {
            "node_id": "summarize",
            "kind": "agent.run",
            "config": {
                "agent_key": "default",
                "input_mapping": {"message": "Summarize"},
            },
        }
    )
    context = execution_context()
    context = WorkflowExecutionContext(
        organization_id=context.organization_id,
        workflow_run_id=context.workflow_run_id,
        node_id=context.node_id,
        actor_user_id=None,
        actor_role=None,
        request_id=context.request_id,
        trace_id=context.trace_id,
        input_data=context.input_data,
        step_outputs=context.step_outputs,
    )

    with pytest.raises(WorkflowNodeExecutionError, match="ACTOR_REQUIRED"):
        await executor_for(agent_core).execute(node, context)
    assert agent_core.handle_calls == []


@pytest.mark.asyncio
async def test_unregistered_agent_key_is_rejected_before_agent_core_call():
    agent_core = AgentCoreFake()
    node = WorkflowNode.model_validate(
        {
            "node_id": "summarize",
            "kind": "agent.run",
            "config": {
                "agent_key": "unregistered.agent",
                "input_mapping": {"message": "Summarize"},
            },
        }
    )

    with pytest.raises(WorkflowNodeExecutionError, match="AGENT_KEY_NOT_REGISTERED"):
        await executor_for(agent_core).execute(node, execution_context())
    assert agent_core.handle_calls == []


@pytest.mark.asyncio
async def test_agent_run_fails_closed_without_durable_harness():
    agent_core = AgentCoreFake(
        agent_result=SimpleNamespace(
            status="completed",
            response="not persisted",
            plan=SimpleNamespace(plan_id=uuid4()),
            harness_snapshot=SimpleNamespace(run_id=uuid4()),
            error_code=None,
        )
    )
    agent_core.durable_harness_configured = False
    node = WorkflowNode.model_validate(
        {
            "node_id": "summarize",
            "kind": "agent.run",
            "config": {
                "agent_key": "default",
                "input_mapping": {"message": "Summarize"},
            },
        }
    )

    with pytest.raises(WorkflowNodeExecutionError, match="HARNESS_NOT_DURABLE"):
        await executor_for(agent_core).execute(node, execution_context())
    assert agent_core.handle_calls == []


@pytest.mark.asyncio
async def test_run_if_false_skips_tool_without_dispatching_side_effect():
    agent_core = AgentCoreFake(
        operation_result=ToolExecutionResult(
            request_id=uuid4(),
            status=ExecutionStatus.ACCEPTED,
            operation_id=uuid4(),
        )
    )
    node = WorkflowNode.model_validate(
        {
            "node_id": "update_inventory",
            "kind": "tool.execute",
            "run_if": {"$ref": "steps.check.matched"},
            "config": {
                "tool_id": "inventory.update",
                "input_mapping": {
                    "tool_version": "1",
                    "arguments": {"sku": "ABC-1"},
                },
            },
        }
    )
    context = execution_context()
    context = WorkflowExecutionContext(
        organization_id=context.organization_id,
        workflow_run_id=context.workflow_run_id,
        node_id=node.node_id,
        actor_user_id=context.actor_user_id,
        actor_role=context.actor_role,
        request_id=context.request_id,
        trace_id=context.trace_id,
        input_data=context.input_data,
        step_outputs={"check": {"matched": False}},
    )

    result = await executor_for(agent_core).execute(node, context)

    assert result.status == "completed"
    assert result.output == {"skipped": True}
    assert agent_core.operation_calls == []


@pytest.mark.asyncio
async def test_run_if_reference_must_resolve_to_a_boolean():
    node = WorkflowNode.model_validate(
        {
            "node_id": "update_inventory",
            "kind": "tool.execute",
            "run_if": {"$ref": "steps.check.matched"},
            "config": {
                "tool_id": "inventory.update",
                "input_mapping": {
                    "tool_version": "1",
                    "arguments": {"sku": "ABC-1"},
                },
            },
        }
    )
    context = execution_context()
    context = WorkflowExecutionContext(
        organization_id=context.organization_id,
        workflow_run_id=context.workflow_run_id,
        node_id=node.node_id,
        actor_user_id=context.actor_user_id,
        actor_role=context.actor_role,
        request_id=context.request_id,
        trace_id=context.trace_id,
        input_data=context.input_data,
        step_outputs={"check": {"matched": "false"}},
    )

    with pytest.raises(WorkflowNodeExecutionError, match="RUN_IF_NOT_BOOLEAN"):
        await WorkflowNodeExecutor(AgentCoreFake()).execute(node, context)


@pytest.mark.asyncio
async def test_privileged_workflow_node_fails_closed_when_membership_is_revoked():
    agent_core = AgentCoreFake(
        agent_result=SimpleNamespace(
            status="completed", response="must not run",
            plan=SimpleNamespace(plan_id=uuid4()),
            harness_snapshot=SimpleNamespace(run_id=uuid4()), error_code=None,
        )
    )
    identity = IdentityProviderFake(active=False)
    node = WorkflowNode.model_validate(
        {"node_id": "summarize", "kind": "agent.run",
         "config": {"agent_key": "default", "input_mapping": {"message": "Summarize"}}}
    )
    with pytest.raises(WorkflowNodeExecutionError, match="MEMBERSHIP_REVOKED"):
        await WorkflowNodeExecutor(agent_core, identity_provider=identity).execute(
            node, execution_context()
        )
    assert len(identity.calls) == 1
    assert agent_core.handle_calls == []


@pytest.mark.asyncio
async def test_privileged_workflow_node_uses_current_membership_role():
    agent_result = SimpleNamespace(
        status="completed", response="Order summary",
        plan=SimpleNamespace(plan_id=uuid4()),
        harness_snapshot=SimpleNamespace(run_id=uuid4()), error_code=None,
    )
    agent_core = AgentCoreFake(agent_result=agent_result)
    identity = IdentityProviderFake(role="manager")
    node = WorkflowNode.model_validate(
        {"node_id": "summarize", "kind": "agent.run",
         "config": {"agent_key": "default", "input_mapping": {"message": "Summarize"}}}
    )
    result = await WorkflowNodeExecutor(agent_core, identity_provider=identity).execute(
        node, execution_context()
    )
    assert result.status == "completed"
    assert agent_core.handle_calls[0]["context"].role == "manager"
    assert len(identity.calls) == 1
