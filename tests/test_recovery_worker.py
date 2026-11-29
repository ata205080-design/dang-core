from uuid import uuid4

import pytest

from dang.tools.recovery import RecoveryAction, RecoveryPlan
from dang.tools.recovery_worker import RecoveryWorker
from dang.tools.supabase_execution_persistence import RunLease, RunLeaseOutcome


class PersistenceFake:
    def __init__(self, outcome=RunLeaseOutcome.ACQUIRED):
        self.outcome = outcome
        self.released = []

    async def claim_run(self, **kwargs):
        if self.outcome != RunLeaseOutcome.ACQUIRED:
            return RunLease(outcome=self.outcome, run_id=kwargs["run_id"])
        return RunLease(
            outcome=self.outcome,
            run_id=kwargs["run_id"],
            lease_token=uuid4(),
            worker_id=kwargs["worker_id"],
        )

    async def release_run_lease(self, **kwargs):
        self.released.append(kwargs)
        return True


class CoordinatorFake:
    def __init__(self, plan):
        self.plan = plan
        self.calls = 0

    async def inspect(self, **kwargs):
        self.calls += 1
        return self.plan


class HandlerFake:
    def __init__(self):
        self.calls = []

    async def handle(self, *, plan, lease):
        self.calls.append((plan, lease))
        return "accepted"


@pytest.mark.asyncio
async def test_worker_claims_run_handles_safe_pending_step_and_releases_lease():
    organization_id, run_id = uuid4(), uuid4()
    persistence = PersistenceFake()
    plan = RecoveryPlan(
        run_id=run_id,
        action=RecoveryAction.START_PENDING_STEP,
        next_step_index=2,
    )
    coordinator = CoordinatorFake(plan)
    handler = HandlerFake()
    worker = RecoveryWorker(
        persistence=persistence,
        coordinator=coordinator,
        handler=handler,
        worker_id="recovery-worker-1",
    )

    result = await worker.run_once(
        organization_id=organization_id,
        run_id=run_id,
    )

    assert result.outcome == "handled"
    assert result.plan is not None
    assert result.plan.run_id == plan.run_id
    assert result.plan.organization_id == organization_id
    assert len(handler.calls) == 1
    assert len(persistence.released) == 1
    assert persistence.released[0]["lease_token"] == handler.calls[0][1].lease_token


@pytest.mark.asyncio
async def test_worker_does_not_inspect_or_execute_when_lease_is_busy():
    organization_id, run_id = uuid4(), uuid4()
    persistence = PersistenceFake(RunLeaseOutcome.BUSY)
    coordinator = CoordinatorFake(
        RecoveryPlan(run_id=run_id, action=RecoveryAction.START_PENDING_STEP)
    )
    handler = HandlerFake()
    worker = RecoveryWorker(
        persistence=persistence,
        coordinator=coordinator,
        handler=handler,
        worker_id="recovery-worker-1",
    )

    result = await worker.run_once(
        organization_id=organization_id,
        run_id=run_id,
    )

    assert result.outcome == "busy"
    assert coordinator.calls == 0
    assert handler.calls == []
    assert persistence.released == []


@pytest.mark.asyncio
async def test_worker_never_auto_retries_failed_external_action():
    organization_id, run_id = uuid4(), uuid4()
    persistence = PersistenceFake()
    plan = RecoveryPlan(
        run_id=run_id,
        action=RecoveryAction.RETRY_REQUIRES_ATOMIC_CLAIM,
        next_step_index=1,
    )
    coordinator = CoordinatorFake(plan)
    handler = HandlerFake()
    worker = RecoveryWorker(
        persistence=persistence,
        coordinator=coordinator,
        handler=handler,
        worker_id="recovery-worker-1",
    )

    result = await worker.run_once(
        organization_id=organization_id,
        run_id=run_id,
    )

    assert result.outcome == "deferred"
    assert handler.calls == []
    assert len(persistence.released) == 1


@pytest.mark.asyncio
async def test_worker_releases_lease_if_handler_raises():
    class FailingHandler:
        async def handle(self, *, plan, lease):
            raise RuntimeError("handler failed")

    persistence = PersistenceFake()
    coordinator = CoordinatorFake(
        RecoveryPlan(run_id=uuid4(), action=RecoveryAction.START_PENDING_STEP)
    )
    worker = RecoveryWorker(
        persistence=persistence,
        coordinator=coordinator,
        handler=FailingHandler(),
        worker_id="recovery-worker-1",
    )

    with pytest.raises(RuntimeError, match="handler failed"):
        await worker.run_once(
            organization_id=uuid4(),
            run_id=coordinator.plan.run_id,
        )

    assert len(persistence.released) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mismatch", ["run", "worker", "token"])
async def test_worker_rejects_mismatched_acquired_lease_without_inspecting_or_releasing(mismatch):
    organization_id, run_id = uuid4(), uuid4()
    token = uuid4()
    returned_lease = RunLease(
        outcome=RunLeaseOutcome.ACQUIRED,
        run_id=uuid4() if mismatch == "run" else run_id,
        lease_token=None if mismatch == "token" else token,
        worker_id="another-worker" if mismatch == "worker" else "recovery-worker-1",
    )

    class MismatchedClaimPersistence(PersistenceFake):
        async def claim_run(self, **kwargs):
            return returned_lease

    persistence = MismatchedClaimPersistence()
    coordinator = CoordinatorFake(
        RecoveryPlan(run_id=run_id, action=RecoveryAction.START_PENDING_STEP)
    )
    handler = HandlerFake()
    worker = RecoveryWorker(
        persistence=persistence,
        coordinator=coordinator,
        handler=handler,
        worker_id="recovery-worker-1",
    )

    with pytest.raises(ValueError, match="requested run, worker"):
        await worker.run_once(organization_id=organization_id, run_id=run_id)

    assert coordinator.calls == 0
    assert handler.calls == []
    assert persistence.released == []


def test_worker_validates_worker_id_and_lease_duration():
    with pytest.raises(ValueError):
        RecoveryWorker(
            persistence=PersistenceFake(),
            coordinator=CoordinatorFake(
                RecoveryPlan(run_id=uuid4(), action=RecoveryAction.NO_STEPS)
            ),
            handler=HandlerFake(),
            worker_id=" ",
        )
