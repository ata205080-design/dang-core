from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from dang.tools.approvals import ApprovalRecord, ApprovalStatus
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
from dang.tools.supabase_execution_persistence import (
    ReservationOutcome,
    ReservationResult,
)


class DurablePersistenceFake:
    def __init__(
        self,
        outcome=ReservationOutcome.ACQUIRED,
        replay=None,
        approval=None,
    ):
        self.outcome = outcome
        self.replay = replay
        self.approval = approval
        self.reservations = []
        self.completions = []
        self.lease_token = uuid4()
        self.completion_result = True

    async def get_approval(self, *, organization_id, approval_id):
        return self.approval

    def _approval_snapshot(self):
        if self.approval is None:
            return None
        return {
            "tool_id": self.approval.tool_id,
            "tool_version": self.approval.tool_version,
            "arguments": {"warehouse_id": "WH-1"},
            "idempotency_key": "idempotency-key-0001",
            "original_request_id": str(self.approval.request_id),
            "organization_id": str(self.approval.organization_id),
            "actor_user_id": str(self.approval.requester_id),
        }

    async def get_approval_request_snapshot(
        self, *, organization_id, approval_id
    ):
        return self._approval_snapshot()

    async def get_approval_execution_snapshot(
        self,
        *,
        organization_id,
        approval_id,
        requester_id,
        tool_id,
        tool_version,
        payload_fingerprint,
    ):
        return self._approval_snapshot()

    async def reserve_idempotency(self, **kwargs):
        self.reservations.append(kwargs)
        return ReservationResult(
            outcome=self.outcome,
            lease_token=self.lease_token if self.outcome == ReservationOutcome.ACQUIRED else None,
            response=self.replay,
        )

    async def complete_idempotency(self, **kwargs):
        self.completions.append(kwargs)
        return self.completion_result


class ApprovalRepo:
    async def get_valid(self, approval_id):
        return None


class FakeExecutor:
    def __init__(self):
        self.calls = 0

    async def execute(self, payload):
        self.calls += 1
        return type(
            "ExecutorResult",
            (),
            {
                "status": "succeeded",
                "result": {"count": 3},
                "error_code": None,
                "message": None,
                "execution_id": "exec-123",
            },
        )()


@pytest.fixture
def durable_setup():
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
        risk_level=RiskLevel.LOW,
        workflow_id="wf-inventory-read",
        input_schema={
            "type": "object",
            "properties": {"warehouse_id": {"type": "string"}},
            "required": ["warehouse_id"],
            "additionalProperties": False,
        },
    )
    registry = InMemoryToolRegistry([tool])
    idempotency = InMemoryIdempotencyStore()
    approvals = ApprovalRepo()
    executor = FakeExecutor()
    request = ToolExecutionRequest(
        tool_id="inventory.read",
        tool_version="1.0.0",
        arguments={"warehouse_id": "WH-1"},
        idempotency_key="idempotency-key-0001",
    )
    return context, registry, idempotency, approvals, request, executor


def make_dispatcher(durable_setup, persistence):
    context, registry, idempotency, approvals, request, executor = durable_setup
    dispatcher = ToolDispatcher(
        registry=registry,
        idempotency=idempotency,
        approvals=approvals,
        executor=executor,
        execution_persistence=persistence,
    )
    return context, dispatcher, request, executor


@pytest.mark.asyncio
async def test_durable_reservation_is_scoped_and_completed_after_execution(durable_setup):
    persistence = DurablePersistenceFake()
    context, dispatcher, request, executor = make_dispatcher(durable_setup, persistence)
    result = await dispatcher.dispatch(request, context)
    assert result.status == ExecutionStatus.SUCCEEDED
    assert len(persistence.reservations) == 1
    assert persistence.reservations[0]["organization_id"] == context.organization_id
    assert persistence.reservations[0]["request_id"] == str(context.request_id)
    assert len(persistence.completions) == 1
    assert persistence.completions[0]["status"] == "succeeded"
    assert persistence.completions[0]["lease_token"] == persistence.lease_token
    assert executor.calls == 1




@pytest.mark.asyncio
async def test_durable_idempotency_fingerprint_is_bound_to_authenticated_actor(durable_setup):
    persistence = DurablePersistenceFake()
    context, dispatcher, request, executor = make_dispatcher(durable_setup, persistence)

    first = await dispatcher.dispatch(request, context)
    assert first.status == ExecutionStatus.SUCCEEDED
    first_fingerprint = persistence.reservations[0]["payload_fingerprint"]

    persistence.outcome = ReservationOutcome.CONFLICT
    other_actor = context.model_copy(update={"user_id": uuid4()})
    second = await dispatcher.dispatch(request, other_actor)

    assert second.status == ExecutionStatus.REJECTED
    assert second.error_code == "IDEMPOTENCY_CONFLICT"
    assert persistence.reservations[1]["payload_fingerprint"] != first_fingerprint
    assert executor.calls == 1

@pytest.mark.asyncio
async def test_durable_in_progress_reservation_never_calls_executor(durable_setup):
    persistence = DurablePersistenceFake(outcome=ReservationOutcome.IN_PROGRESS)
    context, dispatcher, request, executor = make_dispatcher(durable_setup, persistence)
    result = await dispatcher.dispatch(request, context)
    assert result.status == ExecutionStatus.ACCEPTED
    assert executor.calls == 0
    assert persistence.completions == []


@pytest.mark.asyncio
async def test_durable_payload_conflict_is_rejected(durable_setup):
    persistence = DurablePersistenceFake(outcome=ReservationOutcome.CONFLICT)
    context, dispatcher, request, executor = make_dispatcher(durable_setup, persistence)
    result = await dispatcher.dispatch(request, context)
    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "IDEMPOTENCY_CONFLICT"
    assert executor.calls == 0


@pytest.mark.asyncio
async def test_durable_replay_returns_saved_result_without_execution(durable_setup):
    replay = {
        "request_id": str(uuid4()),
        "status": "succeeded",
        "result": {"count": 8},
        "error_code": None,
        "message": None,
        "workflow_execution_id": "exec-saved",
    }
    persistence = DurablePersistenceFake(
        outcome=ReservationOutcome.REPLAYED,
        replay=replay,
    )
    context, dispatcher, request, executor = make_dispatcher(durable_setup, persistence)
    result = await dispatcher.dispatch(request, context)
    assert result.result == {"count": 8}
    assert result.workflow_execution_id == "exec-saved"
    assert executor.calls == 0
    assert persistence.completions == []


@pytest.mark.asyncio
async def test_durable_approval_is_bound_to_same_request_and_different_approver(
    durable_setup,
):
    import hashlib
    import json

    context, registry, idempotency, approvals, request, executor = durable_setup
    tool = ToolDefinition(
        tool_id="inventory.read",
        version="1.0.0",
        description="Read inventory",
        organization_id=context.organization_id,
        allowed_roles={"operator"},
        risk_level=RiskLevel.MEDIUM,
        approval_required=True,
        workflow_id="wf-inventory-read",
        input_schema={
            "type": "object",
            "properties": {"warehouse_id": {"type": "string"}},
            "required": ["warehouse_id"],
            "additionalProperties": False,
        },
    )
    registry = InMemoryToolRegistry([tool])
    canonical = json.dumps(
        {
            "tool_id": tool.tool_id,
            "version": tool.version,
            "execution_provider": tool.execution_provider,
            "workflow_id": tool.workflow_id,
            **({"execution_target_ref": tool.execution_target_ref} if tool.execution_target_ref is not None else {}),
            "organization_id": str(context.organization_id),
            "actor_user_id": str(context.user_id),
            "arguments": request.arguments,
            "idempotency_key": request.idempotency_key,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    approval = ApprovalRecord(
        approval_id=uuid4(),
        organization_id=context.organization_id,
        request_id=context.request_id,
        requester_id=context.user_id,
        approver_id=uuid4(),
        payload_fingerprint=hashlib.sha256(canonical.encode()).hexdigest(),
        tool_id=tool.tool_id,
        tool_version=tool.version,
        approved=True,
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    persistence = DurablePersistenceFake(approval=approval)
    dispatcher = ToolDispatcher(
        registry=registry,
        idempotency=idempotency,
        approvals=approvals,
        executor=executor,
        execution_persistence=persistence,
    )
    approved_request = request.model_copy(update={"approval_id": approval.approval_id})
    result = await dispatcher.dispatch(approved_request, context)
    assert result.status == ExecutionStatus.SUCCEEDED
    assert executor.calls == 1


@pytest.mark.asyncio
async def test_stale_lease_owner_cannot_report_terminal_success(durable_setup):
    persistence = DurablePersistenceFake()
    persistence.completion_result = False
    context, dispatcher, request, executor = make_dispatcher(durable_setup, persistence)

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.ACCEPTED
    assert result.error_code == "IDEMPOTENCY_LEASE_LOST"
    assert result.result is None
    assert executor.calls == 1
    assert len(persistence.completions) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("replay_status", ["succeeded", "failed"])
@pytest.mark.parametrize("sensitive_key", ["access_token", "api-key", "nestedAuthorization"])
async def test_durable_replay_rejects_sensitive_result_keys(
    durable_setup, replay_status, sensitive_key
):
    context, registry, idempotency, approvals, request, executor = durable_setup
    replay = {
        "request_id": str(context.request_id),
        "status": replay_status,
        "result": {sensitive_key: {"deep": "must-not-be-returned"}},
    }
    persistence = DurablePersistenceFake(
        outcome=ReservationOutcome.REPLAYED,
        replay=replay,
    )
    dispatcher = ToolDispatcher(
        registry=registry,
        idempotency=idempotency,
        approvals=approvals,
        executor=executor,
        execution_persistence=persistence,
    )

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.FAILED
    assert result.error_code == "IDEMPOTENCY_REPLAY_SENSITIVE_RESULT"
    assert result.result is None
    assert executor.calls == 0
    assert persistence.completions == []


@pytest.mark.asyncio
async def test_durable_replay_is_checked_against_output_schema(durable_setup):
    context, registry, idempotency, approvals, request, executor = durable_setup
    tool = await registry.get(context.organization_id, request.tool_id)
    tool = tool.model_copy(
        update={
            "output_schema": {
                "type": "object",
                "properties": {"count": {"type": "integer"}},
                "additionalProperties": False,
            }
        }
    )
    registry = InMemoryToolRegistry([tool])
    replay = {
        "request_id": str(context.request_id),
        "status": "succeeded",
        "result": {"count": "not-an-integer"},
    }
    persistence = DurablePersistenceFake(
        outcome=ReservationOutcome.REPLAYED,
        replay=replay,
    )
    dispatcher = ToolDispatcher(
        registry=registry,
        idempotency=idempotency,
        approvals=approvals,
        executor=executor,
        execution_persistence=persistence,
    )

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.FAILED
    assert result.error_code == "IDEMPOTENCY_REPLAY_INVALID"
    assert result.result is None
    assert executor.calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("approval_status", "approved", "approver_id", "expected_status", "expected_error"),
    [
        (ApprovalStatus.PENDING, False, None, ExecutionStatus.AWAITING_APPROVAL, "APPROVAL_REQUIRED"),
        (ApprovalStatus.REJECTED, False, uuid4(), ExecutionStatus.REJECTED, "APPROVAL_REJECTED"),
        (ApprovalStatus.EXPIRED, False, uuid4(), ExecutionStatus.REJECTED, "APPROVAL_EXPIRED"),
    ],
)
async def test_dispatch_preserves_pending_approval_id_and_fails_closed_for_terminal_states(
    durable_setup,
    approval_status,
    approved,
    approver_id,
    expected_status,
    expected_error,
):
    import hashlib
    import json

    context, registry, idempotency, approvals, request, executor = durable_setup
    tool = ToolDefinition(
        tool_id="inventory.read",
        version="1.0.0",
        description="Read inventory",
        organization_id=context.organization_id,
        allowed_roles={"operator"},
        risk_level=RiskLevel.MEDIUM,
        approval_required=True,
        workflow_id="wf-inventory-read",
        input_schema={
            "type": "object",
            "properties": {"warehouse_id": {"type": "string"}},
            "required": ["warehouse_id"],
            "additionalProperties": False,
        },
    )
    registry = InMemoryToolRegistry([tool])
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "tool_id": tool.tool_id,
                "version": tool.version,
                "execution_provider": tool.execution_provider,
                "workflow_id": tool.workflow_id,
                **(
                    {"execution_target_ref": tool.execution_target_ref}
                    if tool.execution_target_ref is not None
                    else {}
                ),
                "organization_id": str(context.organization_id),
                "actor_user_id": str(context.user_id),
                "arguments": request.arguments,
                "idempotency_key": request.idempotency_key,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    approval_id = uuid4()
    approval = ApprovalRecord(
        approval_id=approval_id,
        organization_id=context.organization_id,
        request_id=context.request_id,
        requester_id=context.user_id,
        approver_id=approver_id,
        payload_fingerprint=fingerprint,
        tool_id=tool.tool_id,
        tool_version=tool.version,
        approved=approved,
        expires_at=(
            datetime.now(UTC) + timedelta(minutes=5)
            if approval_status != ApprovalStatus.EXPIRED
            else datetime.now(UTC) - timedelta(minutes=1)
        ),
        status=approval_status,
    )
    persistence = DurablePersistenceFake(approval=approval)
    dispatcher = ToolDispatcher(
        registry=registry,
        idempotency=idempotency,
        approvals=approvals,
        executor=executor,
        execution_persistence=persistence,
    )

    result = await dispatcher.dispatch(
        request.model_copy(update={"approval_id": approval_id}),
        context,
    )

    assert result.status == expected_status
    assert result.error_code == expected_error
    assert result.approval_id == (
        approval_id if approval_status == ApprovalStatus.PENDING else None
    )
    assert executor.calls == 0
    assert persistence.reservations == []
    assert persistence.completions == []


@pytest.mark.asyncio
async def test_accept_operation_preserves_matching_pending_approval_id(durable_setup):
    import hashlib
    import json

    context, registry, idempotency, approvals, request, executor = durable_setup
    tool = ToolDefinition(
        tool_id="inventory.read",
        version="1.0.0",
        description="Read inventory",
        organization_id=context.organization_id,
        allowed_roles={"operator"},
        risk_level=RiskLevel.MEDIUM,
        approval_required=True,
        workflow_id="wf-inventory-read",
        input_schema={
            "type": "object",
            "properties": {"warehouse_id": {"type": "string"}},
            "required": ["warehouse_id"],
            "additionalProperties": False,
        },
    )
    registry = InMemoryToolRegistry([tool])
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "tool_id": tool.tool_id,
                "version": tool.version,
                "execution_provider": tool.execution_provider,
                "workflow_id": tool.workflow_id,
                **(
                    {"execution_target_ref": tool.execution_target_ref}
                    if tool.execution_target_ref is not None
                    else {}
                ),
                "organization_id": str(context.organization_id),
                "actor_user_id": str(context.user_id),
                "arguments": request.arguments,
                "idempotency_key": request.idempotency_key,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    approval_id = uuid4()
    approval = ApprovalRecord(
        approval_id=approval_id,
        organization_id=context.organization_id,
        request_id=context.request_id,
        requester_id=context.user_id,
        approver_id=None,
        payload_fingerprint=fingerprint,
        tool_id=tool.tool_id,
        tool_version=tool.version,
        approved=False,
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        status=ApprovalStatus.PENDING,
    )
    persistence = DurablePersistenceFake(approval=approval)
    dispatcher = ToolDispatcher(
        registry=registry,
        idempotency=idempotency,
        approvals=approvals,
        executor=executor,
        execution_persistence=persistence,
    )

    class NeverAcceptLedger:
        async def accept(self, **kwargs):
            raise AssertionError("Pending approval must not create an executable operation")

    retry_context = context.model_copy(update={"request_id": uuid4()})
    result = await dispatcher.accept_operation(
        request.model_copy(update={"approval_id": approval_id}),
        retry_context,
        ledger=NeverAcceptLedger(),
    )

    assert result.status == ExecutionStatus.AWAITING_APPROVAL
    assert result.approval_id == approval_id
    assert result.error_code == "APPROVAL_REQUIRED"
    assert executor.calls == 0


@pytest.mark.asyncio
async def test_durable_approval_allows_new_transport_request_id_with_original_snapshot_binding(
    durable_setup,
):
    import hashlib
    import json

    context, registry, idempotency, approvals, request, executor = durable_setup
    tool = await registry.get(context.organization_id, request.tool_id)
    tool = tool.model_copy(update={"approval_required": True})
    registry = InMemoryToolRegistry([tool])
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "tool_id": tool.tool_id,
                "version": tool.version,
                "execution_provider": tool.execution_provider,
                "workflow_id": tool.workflow_id,
                **(
                    {"execution_target_ref": tool.execution_target_ref}
                    if tool.execution_target_ref is not None
                    else {}
                ),
                "organization_id": str(context.organization_id),
                "actor_user_id": str(context.user_id),
                "arguments": request.arguments,
                "idempotency_key": request.idempotency_key,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    approval = ApprovalRecord(
        approval_id=uuid4(),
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
    persistence = DurablePersistenceFake(approval=approval)
    dispatcher = ToolDispatcher(
        registry=registry,
        idempotency=idempotency,
        approvals=approvals,
        executor=executor,
        execution_persistence=persistence,
    )
    retry_context = context.model_copy(update={"request_id": uuid4()})

    result = await dispatcher.dispatch(
        request.model_copy(update={"approval_id": approval.approval_id}),
        retry_context,
    )

    assert result.status == ExecutionStatus.SUCCEEDED
    assert executor.calls == 1
    assert len(persistence.reservations) == 1


@pytest.mark.asyncio
async def test_durable_approval_rejects_snapshot_with_changed_idempotency_key(durable_setup):
    context, registry, idempotency, approvals, request, executor = durable_setup
    tool = await registry.get(context.organization_id, request.tool_id)
    registry = InMemoryToolRegistry([tool.model_copy(update={"approval_required": True})])
    approval = ApprovalRecord(
        approval_id=uuid4(),
        organization_id=context.organization_id,
        request_id=context.request_id,
        requester_id=context.user_id,
        approver_id=uuid4(),
        payload_fingerprint="unused-by-this-fixture",
        tool_id=request.tool_id,
        tool_version=request.tool_version,
        approved=True,
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )

    class TamperedSnapshotPersistence(DurablePersistenceFake):
        async def get_approval_request_snapshot(self, *, organization_id, approval_id):
            snapshot = await super().get_approval_request_snapshot(
                organization_id=organization_id,
                approval_id=approval_id,
            )
            snapshot["idempotency_key"] = "different-idempotency-key-0000"
            return snapshot

    persistence = TamperedSnapshotPersistence(approval=approval)
    dispatcher = ToolDispatcher(
        registry=registry,
        idempotency=idempotency,
        approvals=approvals,
        executor=executor,
        execution_persistence=persistence,
    )

    result = await dispatcher.dispatch(
        request.model_copy(update={"approval_id": approval.approval_id}),
        context,
    )

    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "APPROVAL_SNAPSHOT_MISMATCH"
    assert executor.calls == 0
    assert persistence.reservations == []
