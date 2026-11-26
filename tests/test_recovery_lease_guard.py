from uuid import uuid4

import pytest

from dang.tools.recovery_runtime import WorkerBoundLeasePersistence
from dang.tools.supabase_execution_persistence import RunLease, RunLeaseOutcome


class PersistenceFake:
    def __init__(self, lease):
        self.lease = lease
        self.calls = []

    async def claim_run(self, **kwargs):
        self.calls.append(kwargs)
        return self.lease


@pytest.mark.asyncio
async def test_worker_bound_persistence_rejects_lease_owned_by_another_worker():
    organization_id, run_id, token = uuid4(), uuid4(), uuid4()
    persistence = PersistenceFake(
        RunLease(
            outcome=RunLeaseOutcome.ACQUIRED,
            run_id=run_id,
            lease_token=token,
            worker_id="unexpected-worker",
        )
    )
    guarded = WorkerBoundLeasePersistence(
        persistence, worker_id="expected-worker"
    )

    with pytest.raises(ValueError, match="owner does not match"):
        await guarded.claim_run(
            organization_id=organization_id,
            run_id=run_id,
            worker_id="expected-worker",
        )

    assert len(persistence.calls) == 1
    assert persistence.calls[0]["worker_id"] == "expected-worker"


@pytest.mark.asyncio
async def test_worker_bound_persistence_passes_through_matching_lease():
    organization_id, run_id, token = uuid4(), uuid4(), uuid4()
    lease = RunLease(
        outcome=RunLeaseOutcome.ACQUIRED,
        run_id=run_id,
        lease_token=token,
        worker_id="expected-worker",
    )
    persistence = PersistenceFake(lease)
    guarded = WorkerBoundLeasePersistence(
        persistence, worker_id="expected-worker"
    )

    result = await guarded.claim_run(
        organization_id=organization_id,
        run_id=run_id,
        worker_id="expected-worker",
    )

    assert result is lease
