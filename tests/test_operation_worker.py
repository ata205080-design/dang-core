from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import asyncio

import pytest

from dang.tools.operation_ledger import (
    OperationClaimOutcome,
    OperationLease,
    OutboxLease,
)
from dang.tools.operation_worker import (
    OperationExecutionResult,
    OperationOutboxWorker,
)


class FakeLedger:
    def __init__(self, *, claim_outcome=OperationClaimOutcome.ACQUIRED, operation_status="running"):
        self.organization_id = uuid4()
        self.operation_id = uuid4()
        self.actor_id = uuid4()
        self.outbox_id = uuid4()
        self.lease_token = uuid4()
        self.events = [OutboxLease(
            outbox_id=self.outbox_id,
            organization_id=self.organization_id,
            operation_id=self.operation_id,
            event_type="agent.operation.accepted",
            payload={"operation_id": str(self.operation_id)},
            lease_token=uuid4(),
            attempt_count=1,
            lease_expires_at=datetime.now(UTC) + timedelta(seconds=60),
        )]
        self.claim_outcome = claim_outcome
        self.operation_status = operation_status
        self.next_attempt_at = None
        self.completed_operations = []
        self.completed_outbox = []
        self.failed_outbox = []
        self.complete_result = True
        self.renew_result = "valid"
        self.renewed_outbox = []
        self.renew_outbox_result = True
        self.claimed_outbox_lease_seconds = None
        self.claimed_outbox_limits = []

    async def reconcile_expired_operations(self, *, limit):
        return 0

    async def claim_outbox(self, *, worker_id, limit, lease_seconds=60):
        self.claimed_outbox_lease_seconds = lease_seconds
        self.claimed_outbox_limits.append(limit)
        claimed = self.events[:limit]
        del self.events[:limit]
        return claimed

    async def claim_operation(
        self, *, organization_id, operation_id, worker_id, lease_seconds=60
    ):
        return OperationLease(
            outcome=self.claim_outcome,
            operation_id=self.operation_id,
            organization_id=self.organization_id,
            actor_user_id=self.actor_id,
            operation_type="inventory.adjust",
            idempotency_key="inventory-adjust-000001",
            status=self.operation_status,
            next_attempt_at=self.next_attempt_at,
            lease_token=(
                self.lease_token if self.claim_outcome == OperationClaimOutcome.ACQUIRED else None
            ),
            lease_generation=1 if self.claim_outcome == OperationClaimOutcome.ACQUIRED else None,
            lease_worker_id=(
                "worker-1" if self.claim_outcome == OperationClaimOutcome.ACQUIRED else None
            ),
            lease_expires_at=datetime.now(UTC) + timedelta(seconds=60),
            attempt_count=1,
            payload={"delta": 3},
        )

    async def renew_operation_lease(self, **kwargs):
        if self.renew_result is None:
            return None
        return datetime.now(UTC) + timedelta(seconds=60)

    async def renew_outbox_lease(self, **kwargs):
        self.renewed_outbox.append(kwargs)
        return self.renew_outbox_result

    async def complete_operation(self, **kwargs):
        self.completed_operations.append(kwargs)
        return self.complete_result

    async def complete_outbox(self, **kwargs):
        self.completed_outbox.append(kwargs)
        return True

    async def fail_outbox(self, **kwargs):
        self.failed_outbox.append(kwargs)
        return "pending"


class FakeHandler:
    def __init__(self, result=None, error=None):
        self.result = result or OperationExecutionResult(status="succeeded", result={"updated": 3})
        self.error = error
        self.calls = 0

    async def execute(self, operation):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result


@pytest.mark.asyncio
async def test_worker_renews_outbox_lease_alongside_operation_lease(monkeypatch):
    ledger = FakeLedger()
    ledger.renew_outbox_result = False
    worker = OperationOutboxWorker(
        ledger=ledger, handler=FakeHandler(), worker_id="worker-1", lease_seconds=15
    )
    operation = await ledger.claim_operation(
        organization_id=ledger.organization_id,
        operation_id=ledger.operation_id,
        worker_id="worker-1",
    )

    async def immediate_sleep(_seconds):
        return None

    monkeypatch.setattr("dang.tools.operation_worker.asyncio.sleep", immediate_sleep)
    with pytest.raises(RuntimeError, match="Outbox lease ownership was lost"):
        await worker._renew_operation_lease(operation, ledger.events[0])

    assert ledger.renewed_outbox == [{
        "outbox_id": ledger.outbox_id,
        "lease_token": ledger.events[0].lease_token,
        "lease_seconds": 15,
    }]


@pytest.mark.asyncio
async def test_worker_executes_and_acknowledges_successful_operation():
    ledger = FakeLedger()
    handler = FakeHandler()
    report = await OperationOutboxWorker(
        ledger=ledger, handler=handler, worker_id="worker-1"
    ).run_once()

    assert report.claimed == 1
    assert report.succeeded == 1
    assert handler.calls == 1
    assert ledger.completed_operations[0]["status"] == "succeeded"
    assert ledger.completed_operations[0]["lease_generation"] == 1
    assert len(ledger.completed_outbox) == 1
    assert ledger.failed_outbox == []


@pytest.mark.asyncio
async def test_worker_does_not_ack_or_retry_when_result_persistence_raises():
    ledger = FakeLedger()
    handler = FakeHandler()

    async def fail_completion(**kwargs):
        raise RuntimeError("database unavailable after external side effect")

    ledger.complete_operation = fail_completion

    with pytest.raises(RuntimeError, match="database unavailable"):
        await OperationOutboxWorker(
            ledger=ledger, handler=handler, worker_id="worker-1"
        ).run_once()

    assert handler.calls == 1
    assert ledger.completed_outbox == []
    assert ledger.failed_outbox == []


@pytest.mark.asyncio
async def test_worker_requeues_outbox_after_known_retryable_failure():
    ledger = FakeLedger()
    handler = FakeHandler(OperationExecutionResult(
        status="retryable_failure", error_code="TEMPORARY", retry_delay_seconds=45
    ))
    report = await OperationOutboxWorker(
        ledger=ledger, handler=handler, worker_id="worker-1"
    ).run_once()

    assert report.retry_scheduled == 1
    assert ledger.completed_operations[0]["status"] == "retryable_failure"
    assert ledger.failed_outbox[0]["retry_delay_seconds"] == 45
    assert ledger.completed_outbox == []


@pytest.mark.asyncio
async def test_worker_quarantines_handler_exception_as_unknown_outcome():
    ledger = FakeLedger()
    handler = FakeHandler(error=RuntimeError("connection lost after side effect"))
    report = await OperationOutboxWorker(
        ledger=ledger, handler=handler, worker_id="worker-1"
    ).run_once()

    assert report.quarantined == 1
    assert ledger.completed_operations[0]["status"] == "unknown_outcome"
    assert ledger.completed_operations[0]["error_code"] == "HANDLER_OUTCOME_UNKNOWN"
    assert len(ledger.completed_outbox) == 1


@pytest.mark.asyncio
async def test_worker_requeues_event_while_another_worker_holds_operation_lease():
    ledger = FakeLedger(
        claim_outcome=OperationClaimOutcome.NOT_CLAIMABLE,
        operation_status="running",
    )
    handler = FakeHandler()
    report = await OperationOutboxWorker(
        ledger=ledger, handler=handler, worker_id="worker-2"
    ).run_once()

    assert report.retry_scheduled == 1
    assert handler.calls == 0
    assert ledger.completed_outbox == []
    assert ledger.completed_operations == []
    assert ledger.failed_outbox[0]["error_code"] == "OPERATION_ALREADY_RUNNING"
    assert 59 <= ledger.failed_outbox[0]["retry_delay_seconds"] <= 61


@pytest.mark.asyncio
async def test_worker_does_not_execute_missing_operation():
    ledger = FakeLedger(claim_outcome=OperationClaimOutcome.NOT_FOUND)
    handler = FakeHandler()
    report = await OperationOutboxWorker(
        ledger=ledger, handler=handler, worker_id="worker-1"
    ).run_once()
    assert report.ignored == 1
    assert handler.calls == 0

@pytest.mark.asyncio
async def test_worker_respects_persisted_retry_at_instead_of_spinning_outbox():
    ledger = FakeLedger(
        claim_outcome=OperationClaimOutcome.NOT_CLAIMABLE,
        operation_status="retryable_failure",
    )
    ledger.next_attempt_at = datetime.now(UTC) + timedelta(seconds=90)
    handler = FakeHandler()
    report = await OperationOutboxWorker(
        ledger=ledger, handler=handler, worker_id="worker-1"
    ).run_once()

    assert report.retry_scheduled == 1
    assert 85 <= ledger.failed_outbox[0]["retry_delay_seconds"] <= 90
    assert handler.calls == 0

@pytest.mark.asyncio
async def test_worker_does_not_redeliver_after_handler_error_and_lost_lease():
    ledger = FakeLedger()
    ledger.complete_result = False
    handler = FakeHandler(error=RuntimeError("external side effect may have happened"))
    report = await OperationOutboxWorker(
        ledger=ledger, handler=handler, worker_id="worker-1"
    ).run_once()

    assert report.ignored == 1
    assert handler.calls == 1
    assert ledger.completed_operations[0]["status"] == "unknown_outcome"
    assert ledger.completed_outbox
    assert ledger.claimed_outbox_lease_seconds == 60
    assert ledger.claimed_outbox_limits == [1, 1]
    assert ledger.failed_outbox == []


@pytest.mark.asyncio
async def test_worker_does_not_redeliver_successful_handler_after_lost_lease():
    ledger = FakeLedger()
    ledger.complete_result = False
    handler = FakeHandler()
    report = await OperationOutboxWorker(
        ledger=ledger, handler=handler, worker_id="worker-1"
    ).run_once()

    assert report.ignored == 1
    assert handler.calls == 1
    assert ledger.completed_outbox
    assert ledger.failed_outbox == []

@pytest.mark.asyncio
async def test_worker_quarantines_success_without_result_payload():
    ledger = FakeLedger()
    handler = FakeHandler(OperationExecutionResult(status="succeeded", result=None))
    report = await OperationOutboxWorker(
        ledger=ledger, handler=handler, worker_id="worker-1"
    ).run_once()

    assert report.quarantined == 1
    assert ledger.completed_operations[0]["status"] == "unknown_outcome"
    assert ledger.completed_operations[0]["error_code"] == "HANDLER_RETURNED_INVALID_SUCCESS_RESULT"


@pytest.mark.asyncio
async def test_worker_quarantines_invalid_retry_delay():
    ledger = FakeLedger()
    handler = FakeHandler(OperationExecutionResult(
        status="retryable_failure", error_code="TEMPORARY", retry_delay_seconds=0
    ))
    report = await OperationOutboxWorker(
        ledger=ledger, handler=handler, worker_id="worker-1"
    ).run_once()

    assert report.quarantined == 1
    assert ledger.completed_operations[0]["status"] == "unknown_outcome"
    assert ledger.completed_operations[0]["error_code"] == "HANDLER_RETURNED_INVALID_RETRY_DELAY"

@pytest.mark.asyncio
async def test_worker_stops_handler_and_quarantines_when_lease_renewal_is_lost():
    ledger = FakeLedger()
    ledger.renew_result = None

    class BlockingHandler:
        def __init__(self):
            self.started = False
            self.cancelled = False

        async def execute(self, operation):
            self.started = True
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.cancelled = True
                raise

    handler = BlockingHandler()
    report = await OperationOutboxWorker(
        ledger=ledger, handler=handler, worker_id="worker-1", lease_seconds=15
    ).run_once()

    assert report.quarantined == 1
    assert handler.started is True
    assert handler.cancelled is True
    assert ledger.completed_operations[0]["status"] == "unknown_outcome"
    assert ledger.completed_operations[0]["error_code"] == "OPERATION_LEASE_LOST_DURING_EXECUTION"
    assert len(ledger.completed_outbox) == 1


@pytest.mark.asyncio
async def test_worker_uses_relational_operation_id_not_payload_identifier():
    ledger = FakeLedger()
    ledger.events[0] = replace(
        ledger.events[0],
        payload={"operation_id": str(uuid4())},
    )
    handler = FakeHandler()

    report = await OperationOutboxWorker(
        ledger=ledger, handler=handler, worker_id="worker-1"
    ).run_once()

    assert report.retry_scheduled == 1
    assert handler.calls == 0
    assert ledger.failed_outbox[0]["error_code"] == "OUTBOX_OPERATION_ID_MISMATCH"


@pytest.mark.asyncio
async def test_worker_rejects_unsupported_outbox_event_type():
    ledger = FakeLedger()
    ledger.events[0] = replace(ledger.events[0], event_type="agent.operation.deleted")
    handler = FakeHandler()

    report = await OperationOutboxWorker(
        ledger=ledger, handler=handler, worker_id="worker-1"
    ).run_once()

    assert report.retry_scheduled == 1
    assert handler.calls == 0
    assert ledger.failed_outbox[0]["error_code"] == "OUTBOX_EVENT_TYPE_UNSUPPORTED"



@pytest.mark.asyncio
async def test_worker_quarantines_secret_bearing_result_without_persisting_it():
    ledger = FakeLedger()
    handler = FakeHandler(OperationExecutionResult(
        status="succeeded",
        result={"details": [{"access-token": "must-not-be-persisted"}]},
    ))

    report = await OperationOutboxWorker(
        ledger=ledger, handler=handler, worker_id="worker-1"
    ).run_once()

    assert report.quarantined == 1
    assert ledger.completed_operations[0]["status"] == "unknown_outcome"
    assert ledger.completed_operations[0]["error_code"] == (
        "HANDLER_RESULT_CONTAINS_SENSITIVE_FIELD"
    )
    assert ledger.completed_operations[0].get("result") is None
    assert handler.calls == 1
    assert len(ledger.completed_outbox) == 1
    assert ledger.failed_outbox == []



@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value", "expected_error"),
    [
        ("lease_worker_id", "worker-other", "OPERATION_LEASE_IDENTITY_INVALID"),
        ("organization_id", uuid4(), "OPERATION_LEASE_IDENTITY_INVALID"),
        ("operation_id", uuid4(), "OPERATION_LEASE_IDENTITY_INVALID"),
        ("lease_generation", 0, "OPERATION_LEASE_FENCE_INVALID"),
        ("lease_token", "not-a-uuid", "OPERATION_LEASE_FENCE_INVALID"),
        (
            "lease_expires_at",
            datetime.now(UTC) - timedelta(seconds=1),
            "OPERATION_LEASE_EXPIRED_OR_TOO_CLOSE_TO_EXPIRY",
        ),
        (
            "lease_expires_at",
            datetime.now().replace(tzinfo=None) + timedelta(seconds=60),
            "OPERATION_LEASE_EXPIRY_NOT_TIMEZONE_AWARE",
        ),
    ],
)
async def test_worker_refuses_to_dispatch_with_invalid_claimed_lease(
    field, value, expected_error
):
    ledger = FakeLedger()
    original_claim = ledger.claim_operation

    async def claim_with_invalid_lease(**kwargs):
        operation = await original_claim(**kwargs)
        return replace(operation, **{field: value})

    ledger.claim_operation = claim_with_invalid_lease
    handler = FakeHandler()

    report = await OperationOutboxWorker(
        ledger=ledger, handler=handler, worker_id="worker-1"
    ).run_once()

    assert report.retry_scheduled == 1
    assert handler.calls == 0
    assert ledger.completed_operations == []
    assert ledger.failed_outbox[0]["error_code"] == expected_error

@pytest.mark.asyncio
async def test_worker_cancellation_cancels_handler_and_quarantines_operation():
    ledger = FakeLedger()
    handler_started = asyncio.Event()
    handler_cancelled = asyncio.Event()

    class BlockingHandler:
        async def execute(self, operation):
            handler_started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                handler_cancelled.set()
                raise

    worker = OperationOutboxWorker(
        ledger=ledger, handler=BlockingHandler(), worker_id="worker-1"
    )
    task = asyncio.create_task(worker.run_once())
    await asyncio.wait_for(handler_started.wait(), timeout=1)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert handler_cancelled.is_set()
    assert ledger.completed_operations[0]["status"] == "unknown_outcome"
    assert ledger.completed_operations[0]["error_code"] == (
        "WORKER_CANCELLED_DURING_EXECUTION"
    )
    assert len(ledger.completed_outbox) == 1
    assert ledger.failed_outbox == []

