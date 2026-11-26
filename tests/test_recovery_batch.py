import asyncio
from uuid import uuid4

import pytest

from dang.tools.recovery_batch import (
    RecoveryBatchRunner,
    RecoveryCandidate,
    RecoveryWorkerResult,
)


class CandidateSourceFake:
    def __init__(self, candidates):
        self.candidates = candidates
        self.requested_limit = None

    async def list_candidates(self, *, limit):
        self.requested_limit = limit
        return self.candidates


class WorkerFake:
    def __init__(self, *, fail_run_id=None, delay=0):
        self.fail_run_id = fail_run_id
        self.delay = delay
        self.active = 0
        self.max_active = 0
        self.calls = []

    async def run_once(self, *, organization_id, run_id):
        self.calls.append((organization_id, run_id))
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            if run_id == self.fail_run_id:
                raise RuntimeError("private failure detail")
            return RecoveryWorkerResult(outcome="handled")
        finally:
            self.active -= 1


@pytest.mark.asyncio
async def test_batch_runner_bounds_concurrency_and_processes_all_candidates():
    org_id = uuid4()
    candidates = [
        RecoveryCandidate(organization_id=org_id, run_id=uuid4())
        for _ in range(9)
    ]
    source = CandidateSourceFake(candidates)
    worker = WorkerFake(delay=0.005)
    runner = RecoveryBatchRunner(
        source=source,
        worker=worker,
        max_concurrency=3,
        batch_limit=10,
    )

    result = await runner.run_batch()

    assert source.requested_limit == 10
    assert result.discovered == 9
    assert result.processed == 9
    assert worker.max_active == 3
    assert all(item.result is not None for item in result.items)


@pytest.mark.asyncio
async def test_batch_runner_isolates_candidate_failure_without_leaking_exception_text():
    org_id = uuid4()
    failed_id = uuid4()
    candidates = [
        RecoveryCandidate(organization_id=org_id, run_id=failed_id),
        RecoveryCandidate(organization_id=org_id, run_id=uuid4()),
    ]
    runner = RecoveryBatchRunner(
        source=CandidateSourceFake(candidates),
        worker=WorkerFake(fail_run_id=failed_id),
    )

    result = await runner.run_batch()

    assert result.processed == 2
    assert result.items[0].error == "RuntimeError: recovery attempt failed"
    assert "private failure detail" not in result.items[0].error
    assert result.items[1].result is not None


@pytest.mark.asyncio
async def test_batch_runner_rejects_duplicate_candidates():
    candidate = RecoveryCandidate(organization_id=uuid4(), run_id=uuid4())
    runner = RecoveryBatchRunner(
        source=CandidateSourceFake([candidate, candidate]),
        worker=WorkerFake(),
    )

    with pytest.raises(ValueError, match="duplicate"):
        await runner.run_batch()


@pytest.mark.asyncio
async def test_batch_runner_rejects_source_exceeding_limit():
    org_id = uuid4()
    candidates = [
        RecoveryCandidate(organization_id=org_id, run_id=uuid4())
        for _ in range(3)
    ]
    runner = RecoveryBatchRunner(
        source=CandidateSourceFake(candidates),
        worker=WorkerFake(),
        batch_limit=2,
    )

    with pytest.raises(ValueError, match="exceeded"):
        await runner.run_batch()


def test_batch_runner_validates_limits():
    source = CandidateSourceFake([])
    worker = WorkerFake()

    with pytest.raises(ValueError, match="concurrency"):
        RecoveryBatchRunner(source=source, worker=worker, max_concurrency=0)

    with pytest.raises(ValueError, match="batch"):
        RecoveryBatchRunner(source=source, worker=worker, batch_limit=101)
