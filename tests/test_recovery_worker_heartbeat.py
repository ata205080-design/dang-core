import asyncio
from uuid import uuid4

import pytest

from dang.tools.recovery import RecoveryAction, RecoveryPlan
from dang.tools.recovery_worker import RecoveryWorker
from dang.tools.supabase_execution_persistence import (
    RunLease,
    RunLeaseOutcome,
)


class PersistenceFake:
    def __init__(self, *, renew_outcome=RunLeaseOutcome.ACQUIRED, renew_error=None):
        self.renew_outcome = renew_outcome
        self.renew_error = renew_error
        self.renew_calls = []
        self.released = []

    async def claim_run(self, **kwargs):
        return RunLease(
            outcome=RunLeaseOutcome.ACQUIRED,
            run_id=kwargs["run_id"],
            lease_token=uuid4(),
            worker_id=kwargs["worker_id"],
        )

    async def renew_run_lease(self, **kwargs):
        self.renew_calls.append(kwargs)
        if self.renew_error is not None:
            raise self.renew_error
        return RunLease(
            outcome=self.renew_outcome,
            run_id=kwargs["run_id"],
            lease_token=(
                kwargs["lease_token"]
                if self.renew_outcome == RunLeaseOutcome.ACQUIRED
                else None
            ),
            worker_id=kwargs["worker_id"],
        )

    async def release_run_lease(self, **kwargs):
        self.released.append(kwargs)
        return True


class CoordinatorFake:
    def __init__(self, *, delay=0):
        self.delay = delay
        self.calls = 0

    async def inspect(self, **kwargs):
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        return RecoveryPlan(
            run_id=kwargs["run_id"],
            action=RecoveryAction.START_PENDING_STEP,
            next_step_index=0,
        )


class HandlerFake:
    def __init__(self, *, delay=0):
        self.delay = delay
        self.calls = []
        self.cancelled = False

    async def handle(self, **kwargs):
        self.calls.append(kwargs)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        return "accepted"


def make_worker(persistence, coordinator, handler):
    return RecoveryWorker(
        persistence=persistence,
        coordinator=coordinator,
        handler=handler,
        worker_id="worker-heartbeat",
        lease_seconds=15,
        heartbeat_interval_seconds=0.01,
    )


@pytest.mark.asyncio
async def test_worker_renews_lease_during_long_recovery_and_releases_it():
    org_id, run_id = uuid4(), uuid4()
    persistence = PersistenceFake()
    coordinator = CoordinatorFake(delay=0.04)
    handler = HandlerFake(delay=0.04)

    result = await make_worker(persistence, coordinator, handler).run_once(
        organization_id=org_id,
        run_id=run_id,
    )

    assert result.outcome == "handled"
    assert persistence.renew_calls
    assert len(handler.calls) == 1
    assert len(persistence.released) == 1
    assert persistence.released[0]["lease_token"] == handler.calls[0]["lease"].lease_token


@pytest.mark.asyncio
async def test_worker_reports_lost_lease_when_database_rejects_renewal():
    org_id, run_id = uuid4(), uuid4()
    persistence = PersistenceFake(renew_outcome=RunLeaseOutcome.LOST)
    coordinator = CoordinatorFake(delay=0.2)
    handler = HandlerFake()

    result = await make_worker(persistence, coordinator, handler).run_once(
        organization_id=org_id,
        run_id=run_id,
    )

    assert result.outcome == "lease_lost"
    assert handler.calls == []
    assert len(persistence.released) == 1


@pytest.mark.asyncio
async def test_worker_reports_unconfirmed_lease_on_renewal_transport_error():
    org_id, run_id = uuid4(), uuid4()
    persistence = PersistenceFake(renew_error=TimeoutError("private transport detail"))
    coordinator = CoordinatorFake(delay=0.2)
    handler = HandlerFake()

    result = await make_worker(persistence, coordinator, handler).run_once(
        organization_id=org_id,
        run_id=run_id,
    )

    assert result.outcome == "lease_unconfirmed"
    assert handler.calls == []
    assert "private transport detail" not in result.detail
    assert len(persistence.released) == 1


@pytest.mark.asyncio
async def test_worker_cancels_long_handler_when_lease_is_lost():
    org_id, run_id = uuid4(), uuid4()
    persistence = PersistenceFake(renew_outcome=RunLeaseOutcome.LOST)
    coordinator = CoordinatorFake()
    handler = HandlerFake(delay=0.2)

    result = await make_worker(persistence, coordinator, handler).run_once(
        organization_id=org_id,
        run_id=run_id,
    )

    assert result.outcome == "lease_lost"
    assert len(handler.calls) == 1
    assert handler.cancelled is True
    assert len(persistence.released) == 1


@pytest.mark.asyncio
async def test_worker_does_not_renew_or_execute_when_lease_is_busy():
    org_id, run_id = uuid4(), uuid4()

    class BusyPersistence(PersistenceFake):
        async def claim_run(self, **kwargs):
            return RunLease(outcome=RunLeaseOutcome.BUSY, run_id=kwargs["run_id"])

    persistence = BusyPersistence()
    coordinator = CoordinatorFake()
    handler = HandlerFake()

    result = await RecoveryWorker(
        persistence=persistence,
        coordinator=coordinator,
        handler=handler,
        worker_id="worker-busy",
    ).run_once(organization_id=org_id, run_id=run_id)

    assert result.outcome == "busy"
    assert persistence.renew_calls == []
    assert persistence.released == []
    assert coordinator.calls == 0
    assert handler.calls == []


def test_worker_validates_heartbeat_interval():
    persistence = PersistenceFake()
    coordinator = CoordinatorFake()
    handler = HandlerFake()

    with pytest.raises(ValueError, match="Heartbeat interval"):
        RecoveryWorker(
            persistence=persistence,
            coordinator=coordinator,
            handler=handler,
            worker_id="worker-invalid-heartbeat",
            lease_seconds=15,
            heartbeat_interval_seconds=15,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "wrong_field",
    ["worker_id", "lease_token", "run_id"],
)
async def test_worker_stops_when_renewal_confirms_wrong_lease_identity(wrong_field):
    org_id, run_id = uuid4(), uuid4()
    persistence = PersistenceFake()

    original_renew = persistence.renew_run_lease

    async def mismatched_renew(**kwargs):
        lease = await original_renew(**kwargs)
        if wrong_field == "worker_id":
            return RunLease(
                outcome=RunLeaseOutcome.ACQUIRED,
                run_id=lease.run_id,
                lease_token=lease.lease_token,
                worker_id="different-worker",
            )
        if wrong_field == "lease_token":
            return RunLease(
                outcome=RunLeaseOutcome.ACQUIRED,
                run_id=lease.run_id,
                lease_token=uuid4(),
                worker_id=lease.worker_id,
            )
        return RunLease(
            outcome=RunLeaseOutcome.ACQUIRED,
            run_id=uuid4(),
            lease_token=lease.lease_token,
            worker_id=lease.worker_id,
        )

    persistence.renew_run_lease = mismatched_renew
    coordinator = CoordinatorFake(delay=0.2)
    handler = HandlerFake(delay=0.2)

    result = await make_worker(persistence, coordinator, handler).run_once(
        organization_id=org_id,
        run_id=run_id,
    )

    assert result.outcome == "lease_unconfirmed"
    assert handler.cancelled is True
    assert len(persistence.released) == 1
