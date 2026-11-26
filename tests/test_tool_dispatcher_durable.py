from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from dang.tools.approvals import ApprovalRecord
from dang.tools.contracts import ExecutionStatus
from dang.tools.dispatcher import ToolDispatcher
from dang.tools.supabase_execution_persistence import ReservationOutcome, ReservationResult


class DurablePersistenceFake:
    def __init__(self, outcome=ReservationOutcome.ACQUIRED, replay=None, approval=None):
        self.outcome = outcome
        self.replay = replay
        self.approval = approval
        self.reservations = []
        self.completions = []

    async def get_approval(self, *, organization_id, approval_id):
        return self.approval

    async def reserve_idempotency(self, **kwargs):
        self.reservations.append(kwargs)
        return ReservationResult(
            outcome=self.outcome,
            response=self.replay,
        )

    async def complete_idempotency(self, **kwargs):
        self.completions.append(kwargs)
        return True


def make_durable_dispatcher(setup, persistence):
    context, base_dispatcher, request, executor = setup
    dispatcher = ToolDispatcher(
        registry=base_dispatcher._registry,
        idempotency=base_dispatcher._idempotency,
        approvals=base_dispatcher._approvals,
        executor=executor,
        execution_persistence=persistence,
    )
    return context, dispatcher, request, executor


@pytest.mark.asyncio
async def test_durable_reservation_is_scoped_and_completed_after_execution(setup):
    persistence = DurablePersistenceFake()
    context, dispatcher, request, executor = make_durable_dispatcher(setup, persistence)

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.SUCCEEDED
    assert len(persistence.reservations) == 1
    assert persistence.reservations[0]["organization_id"] == context.organization_id
    assert persistence.reservations[0]["request_id"] == str(context.request_id)
    assert len(persistence.completions) == 1
    assert persistence.completions[0]["status"] == "succeeded"
    assert executor.calls == 1


@pytest.mark.asyncio
async def test_durable_in_progress_reservation_never_calls_executor(setup):
    persistence = DurablePersistenceFake(outcome=ReservationOutcome.IN_PROGRESS)
    context, dispatcher, request, executor = make_durable_dispatcher(setup, persistence)

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.ACCEPTED
    assert executor.calls == 0
    assert persistence.completions == []


@pytest.mark.asyncio
async def test_durable_payload_conflict_is_rejected(setup):
    persistence = DurablePersistenceFake(outcome=ReservationOutcome.CONFLICT)
    context, dispatcher, request, executor = make_durable_dispatcher(setup, persistence)

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "IDEMPOTENCY_CONFLICT"
    assert executor.calls == 0


@pytest.mark.asyncio
async def test_durable_replay_returns_saved_result_without_execution(setup):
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
    context, dispatcher, request, executor = make_durable_dispatcher(setup, persistence)

    result = await dispatcher.dispatch(request, context)

    assert result.result == {"count": 8}
    assert result.workflow_execution_id == "exec-saved"
    assert executor.calls == 0
    assert persistence.completions == []


@pytest.mark.asyncio
async def test_durable_approval_is_bound_to_same_request_and_different_approver(setup):
    context, base_dispatcher, request, executor = setup
    from dang.tools.contracts import RiskLevel, ToolDefinition
    from dang.tools.registry import InMemoryToolRegistry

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
    base_dispatcher._registry = InMemoryToolRegistry([tool])
    fingerprint = __import__("hashlib").sha256(
        __import__("json").dumps(
            {
                "tool_id": tool.tool_id,
                "version": tool.version,
                "organization_id": str(context.organization_id),
                "arguments": request.arguments,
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
        tool_id=tool.tool_id,
        tool_version=tool.version,
        approved=True,
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    persistence = DurablePersistenceFake(approval=approval)
    request = request.model_copy(update={"approval_id": approval.approval_id})
    dispatcher = ToolDispatcher(
        registry=base_dispatcher._registry,
        idempotency=base_dispatcher._idempotency,
        approvals=base_dispatcher._approvals,
        executor=executor,
        execution_persistence=persistence,
    )

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.SUCCEEDED
    assert executor.calls == 1
