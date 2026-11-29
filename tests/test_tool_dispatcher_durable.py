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
        self.accepted = []
        self.lease_token = uuid4()
        self.completion_result = True

    async def get_approval(self, *, organization_id, approval_id):
        return self.approval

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
        return {
            "tool_id": "inventory.read",
            "tool_version": "1.0.0",
            "arguments": {"warehouse_id": "WH-1"},
            "idempotency_key": "idempotency-key-0001",
        }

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

    async def mark_idempotency_accepted(self, **kwargs):
        self.accepted.append(kwargs)
        return True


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
async def test_durable_fingerprint_is_bound_to_authenticated_actor(durable_setup):
    persistence = DurablePersistenceFake(outcome=ReservationOutcome.IN_PROGRESS)
    context, dispatcher, request, executor = make_dispatcher(durable_setup, persistence)
    other_actor = context.model_copy(update={"user_id": uuid4()})

    first = await dispatcher.dispatch(request, context)
    second = await dispatcher.dispatch(request, other_actor)

    assert first.status == ExecutionStatus.ACCEPTED
    assert second.status == ExecutionStatus.ACCEPTED
    assert len(persistence.reservations) == 2
    assert (
        persistence.reservations[0]["payload_fingerprint"]
        != persistence.reservations[1]["payload_fingerprint"]
    )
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
    assert result.request_id == context.request_id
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
            "organization_id": str(context.organization_id),
            "actor_user_id": str(context.user_id),
            "arguments": request.arguments,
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
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("executor_result", "expected_error"),
    [
        (
            {"status": "succeeded", "result": {"count": "invalid"}},
            "EXECUTOR_OUTPUT_SCHEMA_MISMATCH",
        ),
        (
            {"status": "succeeded", "result": None},
            "EXECUTOR_OUTPUT_MISSING",
        ),
    ],
)
async def test_durable_success_with_invalid_output_is_quarantined(
    durable_setup, executor_result, expected_error
):
    context, registry, idempotency, approvals, request, executor = durable_setup
    tool = await registry.get(context.organization_id, request.tool_id)
    tool = tool.model_copy(
        update={
            "output_schema": {
                "type": "object",
                "properties": {"count": {"type": "integer"}},
                "required": ["count"],
                "additionalProperties": False,
            }
        }
    )
    registry = InMemoryToolRegistry([tool])

    class InvalidOutputExecutor:
        def __init__(self):
            self.calls = 0

        async def execute(self, payload):
            self.calls += 1
            return type(
                "ExecutorResult",
                (),
                {
                    **executor_result,
                    "error_code": None,
                    "message": None,
                    "execution_id": "exec-side-effect-123",
                },
            )()

    invalid_executor = InvalidOutputExecutor()
    persistence = DurablePersistenceFake()
    dispatcher = ToolDispatcher(
        registry=registry,
        idempotency=idempotency,
        approvals=approvals,
        executor=invalid_executor,
        execution_persistence=persistence,
    )

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.ACCEPTED
    assert result.error_code == expected_error
    assert result.workflow_execution_id is None
    assert len(persistence.accepted) == 1
    assert persistence.accepted[0]["response"]["status"] == "accepted"
    assert persistence.accepted[0]["response"]["error_code"] == expected_error
    assert persistence.completions == []
    assert invalid_executor.calls == 1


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
