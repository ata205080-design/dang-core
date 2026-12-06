import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from dang.core.harness import HarnessSnapshot, HarnessState
from dang.core.harness_persistence import HarnessPersistenceError
from dang.tools.recovery import RecoveryAction, RecoveryPlan
from dang.tools.recovery_worker import LeaseRenewalUnconfirmed, RecoveryWorker
from dang.tools.supabase_execution_persistence import RunLease, RunLeaseOutcome


class PersistenceFake:
    def __init__(self, outcome=RunLeaseOutcome.ACQUIRED, renew_error=None, release_result=True):
        self.outcome = outcome
        self.renew_error = renew_error
        self.release_result = release_result
        self.released = []

    async def claim_run(self, **kwargs):
        if self.outcome != RunLeaseOutcome.ACQUIRED:
            return RunLease(outcome=self.outcome, run_id=kwargs["run_id"])
        return RunLease(
            outcome=self.outcome,
            run_id=kwargs["run_id"],
            lease_token=uuid4(),
            worker_id=kwargs["worker_id"],
            expires_at=datetime.now(UTC) + timedelta(seconds=60),
        )

    async def renew_run_lease(self, **kwargs):
        if self.renew_error is not None:
            raise self.renew_error
        return RunLease(
            outcome=RunLeaseOutcome.ACQUIRED,
            run_id=kwargs["run_id"],
            lease_token=kwargs["lease_token"],
            worker_id=kwargs["worker_id"],
            expires_at=datetime.now(UTC) + timedelta(seconds=60),
        )

    async def release_run_lease(self, **kwargs):
        self.released.append(kwargs)
        return self.release_result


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
async def test_worker_leaves_lease_to_expire_if_handler_raises():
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


class CheckpointStoreFake:
    def __init__(self, snapshot=None, error=None):
        self.snapshot = snapshot
        self.error = error
        self.calls = []

    async def load_latest(self, *, organization_id, run_id):
        self.calls.append((organization_id, run_id))
        if self.error is not None:
            raise self.error
        return self.snapshot


class HarnessAwareHandlerFake(HandlerFake):
    def __init__(self):
        super().__init__()
        self.harness_calls = []

    async def handle_with_harness(self, *, plan, lease, harness_snapshot):
        self.harness_calls.append((plan, lease, harness_snapshot))
        return "resumed-from-checkpoint"


def make_harness_snapshot(*, organization_id, run_id):
    return HarnessSnapshot(
        run_id=run_id,
        organization_id=organization_id,
        actor_id=uuid4(),
        request_id=uuid4(),
        state=HarnessState.PAUSED,
        version=4,
        checkpoint={"cursor": "step-2"},
    )


@pytest.mark.asyncio
async def test_worker_restores_checkpoint_and_passes_it_to_harness_aware_handler():
    organization_id, run_id = uuid4(), uuid4()
    snapshot = make_harness_snapshot(
        organization_id=organization_id,
        run_id=run_id,
    )
    checkpoint_store = CheckpointStoreFake(snapshot=snapshot)
    persistence = PersistenceFake()
    handler = HarnessAwareHandlerFake()
    worker = RecoveryWorker(
        persistence=persistence,
        coordinator=CoordinatorFake(
            RecoveryPlan(run_id=run_id, action=RecoveryAction.CONTINUE_AFTER_COMPLETED)
        ),
        handler=handler,
        worker_id="recovery-worker-harness",
        checkpoint_store=checkpoint_store,
    )

    result = await worker.run_once(
        organization_id=organization_id,
        run_id=run_id,
    )

    assert result.outcome == "handled"
    assert result.harness_snapshot == snapshot
    assert len(handler.harness_calls) == 1
    assert handler.harness_calls[0][2] == snapshot
    assert handler.calls == []
    assert len(persistence.released) == 1


@pytest.mark.asyncio
async def test_worker_does_not_resume_checkpoint_with_legacy_handler():
    organization_id, run_id = uuid4(), uuid4()
    snapshot = make_harness_snapshot(
        organization_id=organization_id,
        run_id=run_id,
    )
    handler = HandlerFake()
    persistence = PersistenceFake()
    worker = RecoveryWorker(
        persistence=persistence,
        coordinator=CoordinatorFake(
            RecoveryPlan(run_id=run_id, action=RecoveryAction.START_PENDING_STEP)
        ),
        handler=handler,
        worker_id="recovery-worker-harness",
        checkpoint_store=CheckpointStoreFake(snapshot=snapshot),
    )

    result = await worker.run_once(
        organization_id=organization_id,
        run_id=run_id,
    )

    assert result.outcome == "deferred"
    assert result.harness_snapshot == snapshot
    assert "cannot consume it" in result.detail
    assert handler.calls == []
    assert len(persistence.released) == 1


@pytest.mark.asyncio
async def test_worker_blocks_execution_when_checkpoint_restore_is_corrupt():
    organization_id, run_id = uuid4(), uuid4()
    persistence = PersistenceFake()
    handler = HarnessAwareHandlerFake()
    worker = RecoveryWorker(
        persistence=persistence,
        coordinator=CoordinatorFake(
            RecoveryPlan(run_id=run_id, action=RecoveryAction.START_PENDING_STEP)
        ),
        handler=handler,
        worker_id="recovery-worker-harness",
        checkpoint_store=CheckpointStoreFake(
            error=HarnessPersistenceError("HARNESS_CHECKPOINT_SNAPSHOT_INVALID")
        ),
    )

    result = await worker.run_once(
        organization_id=organization_id,
        run_id=run_id,
    )

    assert result.outcome == "blocked_checkpoint"
    assert "SNAPSHOT_INVALID" in result.detail
    assert handler.harness_calls == []
    assert len(persistence.released) == 1


@pytest.mark.asyncio
async def test_worker_blocks_on_unexpected_checkpoint_store_failure():
    organization_id, run_id = uuid4(), uuid4()
    persistence = PersistenceFake()
    handler = HarnessAwareHandlerFake()
    worker = RecoveryWorker(
        persistence=persistence,
        coordinator=CoordinatorFake(
            RecoveryPlan(run_id=run_id, action=RecoveryAction.START_PENDING_STEP)
        ),
        handler=handler,
        worker_id="recovery-worker-harness",
        checkpoint_store=CheckpointStoreFake(error=TimeoutError("database unavailable")),
    )

    result = await worker.run_once(
        organization_id=organization_id,
        run_id=run_id,
    )

    assert result.outcome == "blocked_checkpoint"
    assert result.detail == "HARNESS_CHECKPOINT_STORE_UNAVAILABLE"
    assert handler.calls == []
    assert handler.harness_calls == []
    assert len(persistence.released) == 1


@pytest.mark.asyncio
async def test_worker_propagates_checkpoint_cancellation_without_releasing_lease():
    organization_id, run_id = uuid4(), uuid4()
    persistence = PersistenceFake()
    handler = HarnessAwareHandlerFake()
    worker = RecoveryWorker(
        persistence=persistence,
        coordinator=CoordinatorFake(
            RecoveryPlan(run_id=run_id, action=RecoveryAction.START_PENDING_STEP)
        ),
        handler=handler,
        worker_id="recovery-worker-harness",
        checkpoint_store=CheckpointStoreFake(error=asyncio.CancelledError()),
    )

    with pytest.raises(asyncio.CancelledError):
        await worker.run_once(
            organization_id=organization_id,
            run_id=run_id,
        )

    assert handler.calls == []
    assert handler.harness_calls == []
    assert persistence.released == []



@pytest.mark.asyncio
async def test_worker_does_not_release_lease_when_renewal_is_unconfirmed():
    organization_id, run_id = uuid4(), uuid4()
    persistence = PersistenceFake(renew_error=TimeoutError("renewal timed out"))

    class SlowHandler:
        async def handle(self, *, plan, lease):
            await asyncio.Event().wait()

    worker = RecoveryWorker(
        persistence=persistence,
        coordinator=CoordinatorFake(
            RecoveryPlan(run_id=run_id, action=RecoveryAction.START_PENDING_STEP)
        ),
        handler=SlowHandler(),
        worker_id="recovery-worker-uncertain",
        heartbeat_interval_seconds=0.01,
    )

    result = await worker.run_once(
        organization_id=organization_id,
        run_id=run_id,
    )

    assert result.outcome == "lease_unconfirmed"
    assert "left to expire" in result.detail
    assert persistence.released == []



@pytest.mark.asyncio
async def test_worker_rejects_acquired_lease_owned_by_another_worker():
    class WrongWorkerPersistence(PersistenceFake):
        async def claim_run(self, **kwargs):
            return RunLease(
                outcome=RunLeaseOutcome.ACQUIRED,
                run_id=kwargs["run_id"],
                lease_token=uuid4(),
                worker_id="different-worker",
                expires_at=datetime.now(UTC) + timedelta(seconds=60),
            )

    organization_id, run_id = uuid4(), uuid4()
    persistence = WrongWorkerPersistence()
    coordinator = CoordinatorFake(
        RecoveryPlan(run_id=run_id, action=RecoveryAction.START_PENDING_STEP)
    )
    handler = HandlerFake()
    worker = RecoveryWorker(
        persistence=persistence,
        coordinator=coordinator,
        handler=handler,
        worker_id="expected-worker",
    )

    with pytest.raises(LeaseRenewalUnconfirmed, match="mismatched"):
        await worker.run_once(organization_id=organization_id, run_id=run_id)

    assert coordinator.calls == 0
    assert handler.calls == []
    assert persistence.released == []



@pytest.mark.asyncio
async def test_worker_reports_unconfirmed_release_without_claiming_recovery_failed():
    organization_id, run_id = uuid4(), uuid4()
    persistence = PersistenceFake(release_result=False)
    plan = RecoveryPlan(
        run_id=run_id,
        action=RecoveryAction.START_PENDING_STEP,
        next_step_index=3,
    )
    handler = HandlerFake()
    worker = RecoveryWorker(
        persistence=persistence,
        coordinator=CoordinatorFake(plan),
        handler=handler,
        worker_id="recovery-worker-release",
    )

    result = await worker.run_once(
        organization_id=organization_id,
        run_id=run_id,
    )

    assert result.outcome == "lease_release_unconfirmed"
    assert result.plan is not None
    assert result.plan.run_id == plan.run_id
    assert result.plan.organization_id == organization_id
    assert "work completed" in result.detail
    assert len(handler.calls) == 1
    assert len(persistence.released) == 1
