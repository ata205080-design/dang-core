from uuid import uuid4

import pytest

from dang.tools.adapters.local import LocalFunctionExecutor
from dang.tools.adapters.routing import ProviderRoutingExecutor
from dang.tools.approvals import ApprovalStore
from dang.tools.contracts import (
    ExecutionStatus,
    RiskLevel,
    ToolDefinition,
    ToolExecutionRequest,
    TrustedExecutionContext,
)
from dang.tools.dispatcher import ToolDispatcher
from dang.tools.idempotency import InMemoryIdempotencyStore
from dang.tools.registry import InMemoryToolRegistry


class NoApprovalStore(ApprovalStore):
    async def get_valid(self, approval_id):
        return None


def build_context(*, role="operator"):
    organization_id = uuid4()
    user_id = uuid4()
    return TrustedExecutionContext(
        request_id=uuid4(),
        trace_id=uuid4(),
        organization_id=organization_id,
        user_id=user_id,
        role=role,
        permissions={"tool:local.inventory.read:execute"} if role == "operator" else set(),
    )


@pytest.mark.asyncio
async def test_local_executor_runs_through_dispatcher_policy_and_idempotency():
    context = build_context()
    calls = []

    async def read_inventory(arguments, execution_context):
        calls.append((arguments, execution_context.organization_id))
        return {"available": 5}

    tool = ToolDefinition(
        tool_id="local.inventory.read",
        version="1.0.0",
        description="Read local inventory",
        organization_id=context.organization_id,
        allowed_roles={"operator"},
        risk_level=RiskLevel.LOW,
        execution_provider="local",
        execution_target_ref="local.inventory.read",
        input_schema={
            "type": "object",
            "properties": {"warehouse_id": {"type": "string"}},
            "required": ["warehouse_id"],
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {"available": {"type": "integer"}},
            "required": ["available"],
            "additionalProperties": False,
        },
    )
    local = LocalFunctionExecutor({"local.inventory.read": read_inventory})
    dispatcher = ToolDispatcher(
        registry=InMemoryToolRegistry([tool]),
        idempotency=InMemoryIdempotencyStore(),
        approvals=NoApprovalStore(),
        executor=ProviderRoutingExecutor({"local": local}),
    )
    request = ToolExecutionRequest(
        tool_id=tool.tool_id,
        tool_version=tool.version,
        arguments={"warehouse_id": "WH-1"},
        idempotency_key="local-dispatch-integration-001",
    )

    first = await dispatcher.dispatch(request, context)
    replay = await dispatcher.dispatch(request, context)

    assert first.status == ExecutionStatus.SUCCEEDED
    assert first.result == {"available": 5}
    assert replay.status == ExecutionStatus.SUCCEEDED
    assert replay.result == {"available": 5}
    assert len(calls) == 1
    assert calls[0][1] == context.organization_id


@pytest.mark.asyncio
async def test_local_executor_is_not_called_when_dispatcher_denies_role():
    context = build_context(role="viewer")
    calls = []

    async def read_inventory(arguments, execution_context):
        calls.append(True)
        return {"available": 5}

    tool = ToolDefinition(
        tool_id="local.inventory.read",
        version="1.0.0",
        description="Read local inventory",
        organization_id=context.organization_id,
        allowed_roles={"operator"},
        risk_level=RiskLevel.LOW,
        execution_provider="local",
        execution_target_ref="local.inventory.read",
        input_schema={"type": "object", "additionalProperties": False},
    )
    dispatcher = ToolDispatcher(
        registry=InMemoryToolRegistry([tool]),
        idempotency=InMemoryIdempotencyStore(),
        approvals=NoApprovalStore(),
        executor=ProviderRoutingExecutor(
            {"local": LocalFunctionExecutor({"local.inventory.read": read_inventory})}
        ),
    )
    request = ToolExecutionRequest(
        tool_id=tool.tool_id,
        tool_version=tool.version,
        arguments={},
        idempotency_key="local-dispatch-deny-0001",
    )

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "POLICY_DENIED"
    assert calls == []
