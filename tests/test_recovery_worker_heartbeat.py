from uuid import uuid4

import asyncio
import pytest

from dang.tools.recovery import RecoveryAction, RecoveryPlan
from dang.tools.recovery_worker import RecoveryWorker
from dang.tools.supabase_execution_persistence import (
    RunLease,
    RunLeaseOutcome,
)


class PersistenceFake:
    def __init__(self, *, renew_outcome=RunLeaseOutcome.ACQUIRED):
        self.renew_outcome = renew_outcome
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
        return RunLease(
            outcome=self.renew_outcome,
            run_id=kwargs["run_id"],
            lease_token=kwargs["lease_token"]
            if self.renew_outcome == RunLeaseOutcome.ACQUIRED
            else None,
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

    async def handle(self, **kwargs):
        self.calls.append(kwargs)
        if self.delay:
            await asyncio.sleep(self.delay)
        return "accepted"


@pytest.mark.asyncio
async def test_worker_renews_lease_during_long_recovery_and_releases_it():
    org_id, run_id = uuid4(), uuid4()
    persistence = PersistenceFake()
    coordinator = CoordinatorFake(delay=0.04)
    handler = HandlerFake(delay=0.04)
    worker = RecoveryWorker(
        persistence=persistence,
        coordinator=coordinator,
        handler=handler,
        worker_id="worker-heartbeat",
        lease_seconds=15,
        heartbeat_interval_seconds=0.01,
    )

    result = await worker.run_once(organization_id=org_id, run_id=run_id)

    assert result.outcome == "handled"
    assert persistence.renew_calls
    assert len(handler.calls) == 1
    assert len(persistence.released) == 1
    assert persistence.released[0]["lease_token"] == handler.calls[0]["lease"].lease_token


@pytest.mark.asyncio
async def test_worker_stops_action_when_lease_renewal_is_lost():
    org_id, run_id = uuid4(), uuid4()
    persistence = PersistenceFake(renew_outcome=RunLeaseOutcome.LOST)
    coordinator = CoordinatorFake(delay=0.2)
    handler = HandlerFake()
    worker = RecoveryWorker(
        persistence=persistence,
        coordinator=coordinator,
        handler=handler,
        worker_id="worker-lost-lease",
        lease_seconds=15,
        heartbeat_interval_seconds=0.01,
    )

    result = await worker.run_once(organization_id=org_id, run_id=run_id)

    assert result.outcome == "lease_lost"
    assert handler.calls == []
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
    worker = RecoveryWorker(
        persistence=persistence,
        coordinator=coordinator,
        handler=handler,
        worker_id="worker-busy",
    )

    result = await worker.run_once(organization_id=org_id, run_id=run_id)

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
