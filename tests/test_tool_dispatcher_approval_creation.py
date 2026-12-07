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


class ApprovalPersistenceFake:
    def __init__(self):
        self.created = []

    async def create_approval_request(self, **kwargs):
        self.created.append(kwargs)
        return uuid4()


class ApprovalRepo:
    async def get_valid(self, approval_id):
        return None


class NeverExecute:
    async def execute(self, payload):
        raise AssertionError("Executor must not run before approval")


@pytest.mark.asyncio
async def test_dispatch_persists_pending_approval_and_returns_approval_id():
    organization_id, user_id = uuid4(), uuid4()
    context = TrustedExecutionContext(
        request_id=uuid4(),
        trace_id=uuid4(),
        organization_id=organization_id,
        user_id=user_id,
        role="manager",
        permissions={"tool:inventory.adjust:execute"},
    )
    tool = ToolDefinition(
        tool_id="inventory.adjust",
        version="1.0.0",
        description="Adjust inventory",
        organization_id=organization_id,
        allowed_roles={"manager"},
        risk_level=RiskLevel.HIGH,
        approval_required=True,
        execution_target_ref="local.inventory.adjust",
        input_schema={
            "type": "object",
            "properties": {"sku": {"type": "string"}, "quantity": {"type": "integer"}},
            "required": ["sku", "quantity"],
            "additionalProperties": False,
        },
    )
    request = ToolExecutionRequest(
        tool_id="inventory.adjust",
        tool_version="1.0.0",
        arguments={"sku": "SKU-1", "quantity": -3},
        idempotency_key="inventory-adjust-approval-01",
    )
    persistence = ApprovalPersistenceFake()
    dispatcher = ToolDispatcher(
        registry=InMemoryToolRegistry([tool]),
        idempotency=InMemoryIdempotencyStore(),
        approvals=ApprovalRepo(),
        executor=NeverExecute(),
        execution_persistence=persistence,
    )

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.AWAITING_APPROVAL
    assert result.approval_id is not None
    assert result.error_code == "APPROVAL_REQUIRED"
    assert len(persistence.created) == 1
    assert persistence.created[0]["organization_id"] == organization_id
    assert persistence.created[0]["request_id"] == context.request_id
    assert persistence.created[0]["requester_id"] == user_id
    assert persistence.created[0]["tool_id"] == "inventory.adjust"
