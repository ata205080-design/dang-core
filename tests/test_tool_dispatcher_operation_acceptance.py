import hashlib
import json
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
from dang.tools.operation_ledger import (
    OperationAcceptance,
    OperationOutcome,
    canonical_operation_fingerprint,
)
from dang.tools.registry import InMemoryToolRegistry


class ApprovalPersistenceFake:
    def __init__(self, approval=None, snapshot=None):
        self.approval = approval
        self.snapshot = snapshot
        self.created = []

    async def get_approval(self, *, organization_id, approval_id):
        return self.approval

    async def get_approval_request_snapshot(self, **kwargs):
        return self.snapshot

    async def get_approval_execution_snapshot(self, **kwargs):
        return self.snapshot

    async def create_approval_request(self, **kwargs):
        self.created.append(kwargs)
        return uuid4()


class OperationLedgerFake:
    def __init__(self, outcome=OperationOutcome.ACCEPTED, status="accepted", result=None):
        self.outcome = outcome
        self.status = status
        self.result = result
        self.calls = []

    async def accept(self, **kwargs):
        self.calls.append(kwargs)
        return OperationAcceptance(
            outcome=self.outcome,
            operation_id=uuid4() if self.outcome != OperationOutcome.CONFLICT else None,
            status=self.status,
            result=self.result,
            error_code=None,
            created=self.outcome == OperationOutcome.ACCEPTED,
        )


class ExecutorFake:
    def __init__(self):
        self.calls = 0

    async def execute(self, payload):
        self.calls += 1
        raise AssertionError("Acceptance must not execute the external tool")


def make_setup(*, approval_required=False, risk=RiskLevel.LOW, persistence=None):
    organization_id, user_id = uuid4(), uuid4()
    context = TrustedExecutionContext(
        request_id=uuid4(),
        trace_id=uuid4(),
        organization_id=organization_id,
        user_id=user_id,
        role="operator",
        permissions={"tool:inventory.read:execute"},
    )
    tool = ToolDefinition(
        tool_id="inventory.read",
        version="1.0.0",
        description="Read inventory",
        organization_id=organization_id,
        allowed_roles={"operator"},
        risk_level=risk,
        approval_required=approval_required,
        workflow_id=None,
        input_schema={
            "type": "object",
            "properties": {"warehouse_id": {"type": "string"}},
            "required": ["warehouse_id"],
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {"count": {"type": "integer"}},
            "required": ["count"],
            "additionalProperties": False,
        },
    )
    executor = ExecutorFake()
    dispatcher = ToolDispatcher(
        registry=InMemoryToolRegistry([tool]),
        idempotency=InMemoryIdempotencyStore(),
        approvals=object(),
        executor=executor,
        execution_persistence=persistence,
    )
    request = ToolExecutionRequest(
        tool_id="inventory.read",
        tool_version="1.0.0",
        arguments={"warehouse_id": "WH-1"},
        idempotency_key="idempotency-key-0001",
    )
    return context, dispatcher, request, executor


@pytest.mark.asyncio
async def test_accept_operation_persists_versioned_snapshot_without_calling_executor():
    context, dispatcher, request, executor = make_setup()
    ledger = OperationLedgerFake()

    result = await dispatcher.accept_operation(request, context, ledger=ledger)

    assert result.status == ExecutionStatus.ACCEPTED
    assert result.operation_id is not None
    assert executor.calls == 0
    assert len(ledger.calls) == 1
    accepted = ledger.calls[0]
    assert accepted["organization_id"] == context.organization_id
    assert accepted["actor_user_id"] == context.user_id
    assert accepted["operation_type"] == "tool.execute.v1"
    assert accepted["idempotency_key"] == request.idempotency_key
    assert accepted["request_id"] == str(context.request_id)
    assert accepted["payload"]["contract_version"] == "1.2"
    assert accepted["payload"]["tool"] == {
        "tool_id": request.tool_id,
        "version": request.tool_version,
        "execution_provider": "local",
        "workflow_id": None,
    }
    assert accepted["payload"]["execution"]["idempotency_key"] == request.idempotency_key


@pytest.mark.asyncio
async def test_accept_operation_fingerprint_is_stable_across_new_request_and_trace_ids():
    context, dispatcher, request, executor = make_setup()
    ledger = OperationLedgerFake()

    first = await dispatcher.accept_operation(request, context, ledger=ledger)
    retry_context = context.model_copy(
        update={"request_id": uuid4(), "trace_id": uuid4()}
    )
    second = await dispatcher.accept_operation(
        request,
        retry_context,
        ledger=ledger,
    )

    assert first.status == ExecutionStatus.ACCEPTED
    assert second.status == ExecutionStatus.ACCEPTED
    assert len(ledger.calls) == 2
    assert ledger.calls[0]["request_fingerprint"] == ledger.calls[1]["request_fingerprint"]
    assert ledger.calls[0]["request_id"] != ledger.calls[1]["request_id"]
    assert executor.calls == 0


def test_operation_fingerprint_remains_bound_to_tenant_and_actor():
    organization_id, actor_id = uuid4(), uuid4()
    payload = {
        "tool": {"tool_id": "inventory.read", "version": "1.0.0"},
        "input": {"warehouse_id": "WH-1"},
        "execution": {"idempotency_key": "idempotency-key-0001"},
    }

    original = canonical_operation_fingerprint(
        organization_id=organization_id,
        actor_user_id=actor_id,
        operation_type="tool.execute.v1",
        payload=payload,
    )
    different_actor = canonical_operation_fingerprint(
        organization_id=organization_id,
        actor_user_id=uuid4(),
        operation_type="tool.execute.v1",
        payload=payload,
    )
    different_tenant = canonical_operation_fingerprint(
        organization_id=uuid4(),
        actor_user_id=actor_id,
        operation_type="tool.execute.v1",
        payload=payload,
    )

    assert original != different_actor
    assert original != different_tenant


@pytest.mark.asyncio
async def test_accept_operation_rejects_policy_denial_before_ledger_acceptance():
    context, dispatcher, request, _ = make_setup()
    context = context.model_copy(update={"permissions": set()})
    ledger = OperationLedgerFake()

    result = await dispatcher.accept_operation(request, context, ledger=ledger)

    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "POLICY_DENIED"
    assert ledger.calls == []


@pytest.mark.asyncio
async def test_accept_operation_returns_conflict_without_external_execution():
    context, dispatcher, request, executor = make_setup()
    ledger = OperationLedgerFake(outcome=OperationOutcome.CONFLICT)

    result = await dispatcher.accept_operation(request, context, ledger=ledger)

    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "OPERATION_IDEMPOTENCY_CONFLICT"
    assert result.operation_id is None
    assert executor.calls == 0


@pytest.mark.asyncio
async def test_accept_operation_requires_persistent_approval_for_high_risk_tools():
    context, dispatcher, request, _ = make_setup(
        approval_required=True,
        risk=RiskLevel.HIGH,
    )
    ledger = OperationLedgerFake()

    result = await dispatcher.accept_operation(request, context, ledger=ledger)

    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "APPROVAL_PERSISTENCE_REQUIRED"
    assert ledger.calls == []


@pytest.mark.asyncio
async def test_accept_operation_creates_approval_request_without_enqueueing_execution():
    persistence = ApprovalPersistenceFake()
    context, dispatcher, request, executor = make_setup(
        approval_required=True,
        risk=RiskLevel.HIGH,
        persistence=persistence,
    )
    ledger = OperationLedgerFake()

    result = await dispatcher.accept_operation(request, context, ledger=ledger)

    assert result.status == ExecutionStatus.AWAITING_APPROVAL
    assert result.approval_id is not None
    assert len(persistence.created) == 1
    assert ledger.calls == []
    assert executor.calls == 0


@pytest.mark.asyncio
async def test_accept_operation_revalidates_approved_snapshot_before_enqueueing():
    context, dispatcher, request, executor = make_setup(
        approval_required=True,
        risk=RiskLevel.HIGH,
    )
    approval_id = uuid4()
    fingerprint = hashlib.sha256(json.dumps(
        {
            "tool_id": request.tool_id,
            "version": request.tool_version,
            "execution_provider": "local",
            "workflow_id": None,
            "organization_id": str(context.organization_id),
            "actor_user_id": str(context.user_id),
            "arguments": request.arguments,
            "idempotency_key": request.idempotency_key,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()).hexdigest()
    approval = ApprovalRecord(
        approval_id=approval_id,
        organization_id=context.organization_id,
        request_id=context.request_id,
        requester_id=context.user_id,
        approver_id=uuid4(),
        payload_fingerprint=fingerprint,
        tool_id=request.tool_id,
        tool_version=request.tool_version,
        approved=True,
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    expected_snapshot = {
        "tool_id": request.tool_id,
        "tool_version": request.tool_version,
        "arguments": request.arguments,
        "idempotency_key": request.idempotency_key,
        "original_request_id": str(context.request_id),
        "organization_id": str(context.organization_id),
        "actor_user_id": str(context.user_id),
    }
    persistence = ApprovalPersistenceFake(approval=approval, snapshot=expected_snapshot)
    dispatcher._execution_persistence = persistence
    request = request.model_copy(update={"approval_id": approval_id})
    ledger = OperationLedgerFake()

    retry_context = context.model_copy(update={"request_id": uuid4(), "trace_id": uuid4()})
    result = await dispatcher.accept_operation(
        request,
        retry_context,
        ledger=ledger,
    )

    assert result.status == ExecutionStatus.ACCEPTED
    assert ledger.calls[0]["payload"]["execution"]["approval_id"] == str(approval_id)
    assert ledger.calls[0]["request_id"] == str(retry_context.request_id)
    assert executor.calls == 0


@pytest.mark.asyncio
async def test_accept_operation_rejects_approved_snapshot_mismatch():
    context, dispatcher, request, _ = make_setup(
        approval_required=True,
        risk=RiskLevel.HIGH,
    )
    approval_id = uuid4()
    fingerprint = hashlib.sha256(json.dumps(
        {
            "tool_id": request.tool_id,
            "version": request.tool_version,
            "execution_provider": "local",
            "workflow_id": None,
            "organization_id": str(context.organization_id),
            "actor_user_id": str(context.user_id),
            "arguments": request.arguments,
            "idempotency_key": request.idempotency_key,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()).hexdigest()
    approval = ApprovalRecord(
        approval_id=approval_id,
        organization_id=context.organization_id,
        request_id=context.request_id,
        requester_id=context.user_id,
        approver_id=uuid4(),
        payload_fingerprint=fingerprint,
        tool_id=request.tool_id,
        tool_version=request.tool_version,
        approved=True,
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    persistence = ApprovalPersistenceFake(
        approval=approval,
        snapshot={"arguments": {"changed": True}},
    )
    dispatcher._execution_persistence = persistence
    request = request.model_copy(update={"approval_id": approval_id})
    ledger = OperationLedgerFake()

    result = await dispatcher.accept_operation(request, context, ledger=ledger)

    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "APPROVAL_SNAPSHOT_MISMATCH"
    assert ledger.calls == []



@pytest.mark.asyncio
async def test_accept_operation_does_not_return_sensitive_result_from_successful_replay():
    context, dispatcher, request, executor = make_setup()
    tool = await dispatcher._registry.get(context.organization_id, request.tool_id)
    dispatcher._registry = InMemoryToolRegistry([
        tool.model_copy(update={"output_schema": {"type": "object"}})
    ])
    ledger = OperationLedgerFake(
        outcome=OperationOutcome.REPLAYED,
        status="succeeded",
        result={"count": 3, "details": [{"api-token": "must-not-leak"}]},
    )

    result = await dispatcher.accept_operation(request, context, ledger=ledger)

    assert result.status == ExecutionStatus.FAILED
    assert result.error_code == "OPERATION_REPLAY_SENSITIVE_RESULT"
    assert result.result is None
    assert result.operation_id is not None
    assert executor.calls == 0
