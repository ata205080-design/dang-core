from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from dang.tools.approvals import ApprovalRecord
from dang.tools.contracts import (
    ExecutionStatus,
    RiskLevel,
    ToolDefinition,
    ToolExecutionRequest,
    TrustedExecutionContext,
)
from dang.tools.dispatcher import ToolDispatcher
from dang.tools.idempotency import InMemoryIdempotencyStore
from dang.tools.operation_ledger import OperationAcceptance, OperationOutcome
from dang.tools.registry import InMemoryToolRegistry


class OperationLedgerFake:
    def __init__(self, acceptance=None):
        self.acceptance = acceptance or OperationAcceptance(
            outcome=OperationOutcome.ACCEPTED,
            operation_id=uuid4(),
            status="accepted",
            created=True,
        )
        self.calls = []

    async def accept(self, **kwargs):
        self.calls.append(kwargs)
        return self.acceptance


class ApprovalPersistenceFake:
    def __init__(self, approval=None, snapshot=None):
        self.approval = approval
        self.snapshot = snapshot
        self.created_approval_requests = []

    async def get_approval(self, *, organization_id, approval_id):
        return self.approval

    async def create_approval_request(self, **kwargs):
        self.created_approval_requests.append(kwargs)
        return uuid4()

    async def get_approval_execution_snapshot(self, **kwargs):
        return self.snapshot


class ExecutorFake:
    def __init__(self):
        self.calls = 0

    async def execute(self, payload):
        self.calls += 1
        raise AssertionError("accept_operation must never execute a tool inline")


def make_setup(*, risk_level=RiskLevel.LOW, approval_required=False):
    organization_id, user_id = uuid4(), uuid4()
    context = TrustedExecutionContext(
        request_id=uuid4(),
        trace_id=uuid4(),
        organization_id=organization_id,
        user_id=user_id,
        role="operator",
        permissions={"tool:inventory.adjust:execute"},
    )
    tool = ToolDefinition(
        tool_id="inventory.adjust",
        version="1.0.0",
        description="Adjust inventory",
        organization_id=organization_id,
        allowed_roles={"operator"},
        risk_level=risk_level,
        approval_required=approval_required,
        workflow_id="wf-inventory-adjust",
        input_schema={
            "type": "object",
            "properties": {
                "sku": {"type": "string"},
                "quantity": {"type": "integer"},
            },
            "required": ["sku", "quantity"],
            "additionalProperties": False,
        },
    )
    request = ToolExecutionRequest(
        tool_id="inventory.adjust",
        tool_version="1.0.0",
        arguments={"sku": "SKU-100", "quantity": 2},
        idempotency_key="inventory-adjust-request-0001",
    )
    executor = ExecutorFake()
    return context, tool, request, executor


@pytest.mark.asyncio
async def test_accept_operation_persists_work_without_executing_inline():
    context, tool, request, executor = make_setup()
    ledger = OperationLedgerFake()
    dispatcher = ToolDispatcher(
        registry=InMemoryToolRegistry([tool]),
        idempotency=InMemoryIdempotencyStore(),
        approvals=object(),
        executor=executor,
    )

    result = await dispatcher.accept_operation(request, context, ledger=ledger)

    assert result.status == ExecutionStatus.ACCEPTED
    assert result.operation_id == ledger.acceptance.operation_id
    assert len(ledger.calls) == 1
    assert ledger.calls[0]["organization_id"] == context.organization_id
    assert ledger.calls[0]["actor_user_id"] == context.user_id
    assert ledger.calls[0]["request_id"] == str(context.request_id)
    assert executor.calls == 0


@pytest.mark.asyncio
async def test_accept_operation_creates_approval_and_does_not_enqueue_before_approval():
    context, tool, request, executor = make_setup(
        risk_level=RiskLevel.HIGH,
        approval_required=True,
    )
    ledger = OperationLedgerFake()
    persistence = ApprovalPersistenceFake()
    dispatcher = ToolDispatcher(
        registry=InMemoryToolRegistry([tool]),
        idempotency=InMemoryIdempotencyStore(),
        approvals=object(),
        executor=executor,
        execution_persistence=persistence,
    )

    result = await dispatcher.accept_operation(request, context, ledger=ledger)

    assert result.status == ExecutionStatus.AWAITING_APPROVAL
    assert result.error_code == "APPROVAL_REQUIRED"
    assert result.approval_id is not None
    assert len(persistence.created_approval_requests) == 1
    assert persistence.created_approval_requests[0]["organization_id"] == context.organization_id
    assert persistence.created_approval_requests[0]["requester_id"] == context.user_id
    assert persistence.created_approval_requests[0]["execution_snapshot"] == {
        "tool_id": tool.tool_id,
        "tool_version": tool.version,
        "arguments": request.arguments,
        "idempotency_key": request.idempotency_key,
    }
    assert ledger.calls == []
    assert executor.calls == 0


@pytest.mark.asyncio
async def test_accept_operation_replays_succeeded_operation_without_execution():
    context, tool, request, executor = make_setup()
    operation_id = uuid4()
    ledger = OperationLedgerFake(
        OperationAcceptance(
            outcome=OperationOutcome.REPLAYED,
            operation_id=operation_id,
            status="succeeded",
            result={"updated": True},
            created=False,
        )
    )
    dispatcher = ToolDispatcher(
        registry=InMemoryToolRegistry([tool]),
        idempotency=InMemoryIdempotencyStore(),
        approvals=object(),
        executor=executor,
    )

    result = await dispatcher.accept_operation(request, context, ledger=ledger)

    assert result.status == ExecutionStatus.SUCCEEDED
    assert result.operation_id == operation_id
    assert result.result == {"updated": True}
    assert len(ledger.calls) == 1
    assert executor.calls == 0
