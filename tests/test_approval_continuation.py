from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from dang.tools.approvals import ApprovalRecord
from dang.tools.contracts import ExecutionStatus, TrustedExecutionContext
from dang.tools.dispatcher import ToolDispatcher
from dang.tools.idempotency import InMemoryIdempotencyStore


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


def build_approval(*, organization_id, requester_id):
    return ApprovalRecord(
        approval_id=uuid4(),
        organization_id=organization_id,
        request_id=uuid4(),
        requester_id=requester_id,
        approver_id=uuid4(),
        payload_fingerprint="a" * 64,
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
