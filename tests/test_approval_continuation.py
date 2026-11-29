import hashlib
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from dang.tools.approvals import ApprovalRecord
from dang.tools.contracts import (
    ExecutionStatus,
    RiskLevel,
    ToolDefinition,
    TrustedExecutionContext,
)
from dang.tools.dispatcher import ToolDispatcher
from dang.tools.idempotency import InMemoryIdempotencyStore
from dang.tools.supabase_execution_persistence import (
    ReservationOutcome,
    ReservationResult,
)


class RegistryFake:
    async def get(self, organization_id, tool_id):
        raise AssertionError("Invalid approval must be rejected before tool lookup")

    async def list_available(self, organization_id):
        return []


class PersistenceFake:
    def __init__(self, approval):
        self.approval = approval
        self.snapshot_calls = 0

    async def get_approval(self, *, organization_id, approval_id):
        if organization_id != self.approval.organization_id:
            return None
        if approval_id != self.approval.approval_id:
            return None
        return self.approval

    async def get_approval_execution_snapshot(self, **kwargs):
        self.snapshot_calls += 1
        return None


class ExecutorNever:
    async def execute(self, payload):
        raise AssertionError("Rejected continuation must never execute")


def build_approval(*, organization_id, requester_id, payload_fingerprint="a" * 64):
    return ApprovalRecord(
        approval_id=uuid4(),
        organization_id=organization_id,
        request_id=uuid4(),
        requester_id=requester_id,
        approver_id=uuid4(),
        payload_fingerprint=payload_fingerprint,
        tool_id="inventory.adjust",
        tool_version="1.2.0",
        approved=True,
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )


def build_dispatcher(persistence):
    return ToolDispatcher(
        registry=RegistryFake(),
        idempotency=InMemoryIdempotencyStore(),
        approvals=object(),
        executor=ExecutorNever(),
        execution_persistence=persistence,
    )


@pytest.mark.asyncio
async def test_approval_continuation_rejects_a_different_requester_before_snapshot_read():
    organization_id = uuid4()
    original_requester = uuid4()
    approval = build_approval(
        organization_id=organization_id,
        requester_id=original_requester,
    )
    persistence = PersistenceFake(approval)
    dispatcher = build_dispatcher(persistence)
    context = TrustedExecutionContext(
        request_id=uuid4(),
        trace_id=uuid4(),
        organization_id=organization_id,
        user_id=uuid4(),
        role="manager",
        permissions=set(),
    )

    result = await dispatcher.resume_approved(
        approval_id=approval.approval_id,
        context=context,
    )

    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "APPROVAL_NOT_VALID_FOR_REQUESTER"
    assert persistence.snapshot_calls == 0


@pytest.mark.asyncio
async def test_approval_continuation_rejects_expired_approval():
    organization_id, requester_id = uuid4(), uuid4()
    approval = build_approval(
        organization_id=organization_id,
        requester_id=requester_id,
    )
    approval = ApprovalRecord(
        **{
            **approval.__dict__,
            "expires_at": datetime.now(UTC) - timedelta(seconds=1),
        }
    )
    persistence = PersistenceFake(approval)
    dispatcher = build_dispatcher(persistence)
    context = TrustedExecutionContext(
        request_id=uuid4(),
        trace_id=uuid4(),
        organization_id=organization_id,
        user_id=requester_id,
        role="manager",
        permissions=set(),
    )

    result = await dispatcher.resume_approved(
        approval_id=approval.approval_id,
        context=context,
    )

    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "APPROVAL_NOT_VALID_FOR_REQUESTER"
    assert persistence.snapshot_calls == 0


class RegistryAllowed:
    def __init__(self, tool):
        self.tool = tool

    async def get(self, organization_id, tool_id):
        if organization_id == self.tool.organization_id and tool_id == self.tool.tool_id:
            return self.tool
        return None

    async def list_available(self, organization_id):
        return [self.tool] if organization_id == self.tool.organization_id else []


class ExecutorSuccess:
    def __init__(self):
        self.payloads = []

    async def execute(self, payload):
        self.payloads.append(payload)
        return SimpleNamespace(
            status="succeeded",
            result={"ok": True},
            execution_id="external-execution-1",
            error_code=None,
            message=None,
        )


class ContinuationPersistence(PersistenceFake):
    def __init__(self, approval, snapshot):
        super().__init__(approval)
        self.snapshot = snapshot
        self.reservation_calls = []
        self.completed = []

    async def get_approval_execution_snapshot(self, **kwargs):
        self.snapshot_calls += 1
        return self.snapshot

    async def reserve_idempotency(self, **kwargs):
        self.reservation_calls.append(kwargs)
        return ReservationResult(
            outcome=ReservationOutcome.ACQUIRED,
            lease_token=uuid4(),
        )

    async def complete_idempotency(self, **kwargs):
        self.completed.append(kwargs)
        return True


def build_tool(organization_id, *, version="1.2.0", allowed_roles=None):
    return ToolDefinition(
        tool_id="inventory.adjust",
        version=version,
        description="Adjust inventory quantity",
        organization_id=organization_id,
        enabled=True,
        allowed_roles=set(allowed_roles or {"manager"}),
        risk_level=RiskLevel.HIGH,
        approval_required=True,
        workflow_id="inventory-adjust",
        input_schema={
            "type": "object",
            "properties": {"quantity": {"type": "integer"}},
            "required": ["quantity"],
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {"ok": {"type": "boolean"}},
            "required": ["ok"],
            "additionalProperties": False,
        },
    )


def build_valid_snapshot(approval):
    return {
        "tool_id": approval.tool_id,
        "tool_version": approval.tool_version,
        "arguments": {"quantity": 4},
        "idempotency_key": "approved-execution-key-0001",
    }


def build_context(organization_id, requester_id, *, role="manager"):
    return TrustedExecutionContext(
        request_id=uuid4(),
        trace_id=uuid4(),
        organization_id=organization_id,
        user_id=requester_id,
        role=role,
        permissions=set(),
    )


@pytest.mark.asyncio
async def test_approval_continuation_executes_exact_approved_snapshot_once():
    organization_id, requester_id = uuid4(), uuid4()
    approved_arguments = {"quantity": 4}
    fingerprint_payload = json.dumps(
        {
            "tool_id": "inventory.adjust",
            "version": "1.2.0",
            "organization_id": str(organization_id),
            "actor_user_id": str(requester_id),
            "arguments": approved_arguments,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    approval = build_approval(
        organization_id=organization_id,
        requester_id=requester_id,
        payload_fingerprint=hashlib.sha256(fingerprint_payload.encode()).hexdigest(),
    )
    snapshot = build_valid_snapshot(approval)
    persistence = ContinuationPersistence(approval, snapshot)
    executor = ExecutorSuccess()
    tool = build_tool(organization_id)
    dispatcher = ToolDispatcher(
        registry=RegistryAllowed(tool),
        idempotency=InMemoryIdempotencyStore(),
        approvals=object(),
        executor=executor,
        execution_persistence=persistence,
    )

    result = await dispatcher.resume_approved(
        approval_id=approval.approval_id,
        context=build_context(organization_id, requester_id),
    )

    assert result.status == ExecutionStatus.SUCCEEDED
    assert result.request_id == approval.request_id
    assert result.workflow_execution_id == "external-execution-1"
    assert len(executor.payloads) == 1
    assert executor.payloads[0]["input"] == {"quantity": 4}
    assert executor.payloads[0]["execution"]["idempotency_key"] == snapshot["idempotency_key"]
    assert executor.payloads[0]["execution"]["approval_id"] == str(approval.approval_id)
    assert persistence.reservation_calls[0]["request_id"] == str(approval.request_id)
    assert len(persistence.completed) == 1


@pytest.mark.asyncio
async def test_approval_continuation_rejects_malformed_snapshot_without_execution():
    organization_id, requester_id = uuid4(), uuid4()
    approval = build_approval(
        organization_id=organization_id,
        requester_id=requester_id,
    )
    persistence = ContinuationPersistence(approval, {
        "tool_id": approval.tool_id,
        "tool_version": approval.tool_version,
        "arguments": {"quantity": 4},
        "idempotency_key": "short",
        "unexpected": "tampered",
    })
    executor = ExecutorSuccess()
    dispatcher = ToolDispatcher(
        registry=RegistryAllowed(build_tool(organization_id)),
        idempotency=InMemoryIdempotencyStore(),
        approvals=object(),
        executor=executor,
        execution_persistence=persistence,
    )

    result = await dispatcher.resume_approved(
        approval_id=approval.approval_id,
        context=build_context(organization_id, requester_id),
    )

    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "APPROVED_EXECUTION_SNAPSHOT_INVALID"
    assert executor.payloads == []
    assert persistence.reservation_calls == []


@pytest.mark.asyncio
async def test_approval_continuation_rejects_current_tool_version_mismatch():
    organization_id, requester_id = uuid4(), uuid4()
    approval = build_approval(
        organization_id=organization_id,
        requester_id=requester_id,
    )
    persistence = ContinuationPersistence(approval, build_valid_snapshot(approval))
    executor = ExecutorSuccess()
    dispatcher = ToolDispatcher(
        registry=RegistryAllowed(build_tool(organization_id, version="2.0.0")),
        idempotency=InMemoryIdempotencyStore(),
        approvals=object(),
        executor=executor,
        execution_persistence=persistence,
    )

    result = await dispatcher.resume_approved(
        approval_id=approval.approval_id,
        context=build_context(organization_id, requester_id),
    )

    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "APPROVED_TOOL_NO_LONGER_AVAILABLE"
    assert persistence.snapshot_calls == 0
    assert executor.payloads == []


@pytest.mark.asyncio
async def test_approval_continuation_rechecks_current_role_before_execution():
    organization_id, requester_id = uuid4(), uuid4()
    approval = build_approval(
        organization_id=organization_id,
        requester_id=requester_id,
    )
    persistence = ContinuationPersistence(approval, build_valid_snapshot(approval))
    executor = ExecutorSuccess()
    dispatcher = ToolDispatcher(
        registry=RegistryAllowed(build_tool(organization_id, allowed_roles={"owner"})),
        idempotency=InMemoryIdempotencyStore(),
        approvals=object(),
        executor=executor,
        execution_persistence=persistence,
    )

    result = await dispatcher.resume_approved(
        approval_id=approval.approval_id,
        context=build_context(organization_id, requester_id, role="manager"),
    )

    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "POLICY_DENIED"
    assert persistence.snapshot_calls == 0
    assert executor.payloads == []
    assert persistence.reservation_calls == []


@pytest.mark.asyncio
async def test_approval_continuation_rejects_disabled_tool_before_snapshot_read():
    organization_id, requester_id = uuid4(), uuid4()
    approval = build_approval(
        organization_id=organization_id,
        requester_id=requester_id,
    )
    persistence = ContinuationPersistence(approval, build_valid_snapshot(approval))
    executor = ExecutorSuccess()
    disabled_tool = build_tool(organization_id).model_copy(update={"enabled": False})
    dispatcher = ToolDispatcher(
        registry=RegistryAllowed(disabled_tool),
        idempotency=InMemoryIdempotencyStore(),
        approvals=object(),
        executor=executor,
        execution_persistence=persistence,
    )

    result = await dispatcher.resume_approved(
        approval_id=approval.approval_id,
        context=build_context(organization_id, requester_id),
    )

    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "POLICY_DENIED"
    assert persistence.snapshot_calls == 0
    assert persistence.reservation_calls == []
    assert executor.payloads == []


@pytest.mark.asyncio
async def test_approval_continuation_rejects_cross_tenant_tool_before_snapshot_read():
    organization_id, other_organization_id, requester_id = uuid4(), uuid4(), uuid4()
    approval = build_approval(
        organization_id=organization_id,
        requester_id=requester_id,
    )
    persistence = ContinuationPersistence(approval, build_valid_snapshot(approval))
    executor = ExecutorSuccess()
    foreign_tool = build_tool(other_organization_id)

    class ForeignToolRegistry:
        async def get(self, organization_id, tool_id):
            return foreign_tool

        async def list_available(self, organization_id):
            return []

    dispatcher = ToolDispatcher(
        registry=ForeignToolRegistry(),
        idempotency=InMemoryIdempotencyStore(),
        approvals=object(),
        executor=executor,
        execution_persistence=persistence,
    )

    result = await dispatcher.resume_approved(
        approval_id=approval.approval_id,
        context=build_context(organization_id, requester_id),
    )

    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "POLICY_DENIED"
    assert persistence.snapshot_calls == 0
    assert persistence.reservation_calls == []
    assert executor.payloads == []


@pytest.mark.asyncio
async def test_approval_continuation_rejects_snapshot_arguments_not_bound_to_approval():
    organization_id, requester_id = uuid4(), uuid4()
    approval = build_approval(
        organization_id=organization_id,
        requester_id=requester_id,
    )
    altered_snapshot = build_valid_snapshot(approval)
    altered_snapshot["arguments"] = {"quantity": 5}
    persistence = ContinuationPersistence(approval, altered_snapshot)
    executor = ExecutorSuccess()
    dispatcher = ToolDispatcher(
        registry=RegistryAllowed(build_tool(organization_id)),
        idempotency=InMemoryIdempotencyStore(),
        approvals=object(),
        executor=executor,
        execution_persistence=persistence,
    )

    result = await dispatcher.resume_approved(
        approval_id=approval.approval_id,
        context=build_context(organization_id, requester_id),
    )

    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "APPROVED_EXECUTION_SNAPSHOT_MISMATCH"
    assert executor.payloads == []
    assert persistence.reservation_calls == []


@pytest.mark.asyncio
async def test_approval_continuation_rejects_invalid_idempotency_key():
    organization_id, requester_id = uuid4(), uuid4()
    approved_arguments = {"quantity": 4}
    fingerprint_payload = json.dumps(
        {
            "tool_id": "inventory.adjust",
            "version": "1.2.0",
            "organization_id": str(organization_id),
            "actor_user_id": str(requester_id),
            "arguments": approved_arguments,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    approval = build_approval(
        organization_id=organization_id,
        requester_id=requester_id,
        payload_fingerprint=hashlib.sha256(fingerprint_payload.encode()).hexdigest(),
    )
    snapshot = build_valid_snapshot(approval)
    snapshot["idempotency_key"] = "bad"
    persistence = ContinuationPersistence(approval, snapshot)
    executor = ExecutorSuccess()
    dispatcher = ToolDispatcher(
        registry=RegistryAllowed(build_tool(organization_id)),
        idempotency=InMemoryIdempotencyStore(),
        approvals=object(),
        executor=executor,
        execution_persistence=persistence,
    )

    result = await dispatcher.resume_approved(
        approval_id=approval.approval_id,
        context=build_context(organization_id, requester_id),
    )

    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "APPROVED_EXECUTION_SNAPSHOT_INVALID"
    assert executor.payloads == []
    assert persistence.reservation_calls == []
