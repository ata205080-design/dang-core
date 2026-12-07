from __future__ import annotations

from uuid import uuid4

import pytest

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


class ApprovalStoreFake:
    async def get_valid(self, approval_id):
        return None


class ExecutorFake:
    def __init__(self):
        self.calls = 0

    async def execute(self, payload):
        self.calls += 1
        raise AssertionError("High-risk tool must not execute before approval")


@pytest.mark.asyncio
async def test_high_risk_tool_requires_approval_even_when_flag_is_false():
    organization_id = uuid4()
    user_id = uuid4()
    tool = ToolDefinition(
        tool_id="inventory.delete",
        version="1.0.0",
        description="Delete an inventory record",
        organization_id=organization_id,
        allowed_roles={"operator"},
        risk_level=RiskLevel.HIGH,
        approval_required=False,
        execution_target_ref="local.inventory.delete",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    )
    context = TrustedExecutionContext(
        request_id=uuid4(),
        trace_id=uuid4(),
        organization_id=organization_id,
        user_id=user_id,
        role="operator",
        permissions={"tool:inventory.delete:execute"},
    )
    executor = ExecutorFake()
    dispatcher = ToolDispatcher(
        registry=InMemoryToolRegistry([tool]),
        idempotency=InMemoryIdempotencyStore(),
        approvals=ApprovalStoreFake(),
        executor=executor,
    )
    request = ToolExecutionRequest(
        tool_id=tool.tool_id,
        tool_version=tool.version,
        arguments={},
        idempotency_key="high-risk-approval-regression",
    )

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.AWAITING_APPROVAL
    assert result.error_code == "APPROVAL_REQUIRED"
    assert executor.calls == 0
