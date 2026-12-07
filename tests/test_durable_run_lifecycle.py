from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from dang.core.durable_run import (
    DurableRunCoordinator,
    DurableRunLeaseUnavailable,
    DurableRunRecord,
)
from dang.tools.supabase_execution_persistence import RunLease, RunLeaseOutcome


class LifecycleStoreFake:
    def __init__(self):
        self.renewed = None
        self.released = True
        self.finished = True
        self.calls = []

    async def renew_run_lease(self, **kwargs):
        self.calls.append(("renew", kwargs))
        return self.renewed

    async def release_run_lease(self, **kwargs):
        self.calls.append(("release", kwargs))
        return self.released

    async def finish_agent_run(self, **kwargs):
        self.calls.append(("finish", kwargs))
        return self.finished


def make_record_and_lease(worker_id="worker-1"):
    record = DurableRunRecord(
        run_id=uuid4(),
        organization_id=uuid4(),
        actor_id=uuid4(),
        request_id=uuid4(),
        request_fingerprint="a" * 64,
        status="running",
    )
    lease = RunLease(
        outcome=RunLeaseOutcome.ACQUIRED,
        run_id=record.run_id,
        lease_token=uuid4(),
        worker_id=worker_id,
        expires_at=datetime.now(UTC) + timedelta(seconds=30),
    )
    return record, lease


@pytest.mark.asyncio
async def test_durable_run_renewal_preserves_exact_lease_fence():
    store = LifecycleStoreFake()
    record, lease = make_record_and_lease()
    store.renewed = RunLease(
        outcome=RunLeaseOutcome.ACQUIRED,
        run_id=record.run_id,
        lease_token=lease.lease_token,
        worker_id="worker-1",
        expires_at=datetime.now(UTC) + timedelta(seconds=90),
    )
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-1")

    renewed = await coordinator.renew_lease(record, lease)

    assert renewed.lease_token == lease.lease_token
    assert renewed.expires_at > lease.expires_at
    assert store.calls[0][0] == "renew"


@pytest.mark.asyncio
async def test_durable_run_renewal_rejects_replaced_fencing_token():
    store = LifecycleStoreFake()
    record, lease = make_record_and_lease()
    store.renewed = RunLease(
        outcome=RunLeaseOutcome.ACQUIRED,
        run_id=record.run_id,
        lease_token=uuid4(),
        worker_id="worker-1",
        expires_at=datetime.now(UTC) + timedelta(seconds=90),
    )
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-1")

    with pytest.raises(DurableRunLeaseUnavailable, match="FENCE_LOST"):
        await coordinator.renew_lease(record, lease)


@pytest.mark.asyncio
async def test_durable_run_release_requires_database_confirmation():
    store = LifecycleStoreFake()
    record, lease = make_record_and_lease()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-1")

    await coordinator.release_lease(record, lease)
    assert store.calls[0][0] == "release"

    store.released = False
    with pytest.raises(DurableRunLeaseUnavailable, match="RELEASE_REJECTED"):
        await coordinator.release_lease(record, lease)


@pytest.mark.asyncio
async def test_durable_run_finish_calls_atomic_terminal_rpc():
    store = LifecycleStoreFake()
    record, lease = make_record_and_lease()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-1")

    await coordinator.finish_run(
        record, lease, status="failed", error_code="TOOL_TIMEOUT"
    )

    operation, arguments = store.calls[0]
    assert operation == "finish"
    assert arguments["lease_token"] == lease.lease_token
    assert arguments["status"] == "failed"
    assert arguments["error_code"] == "TOOL_TIMEOUT"


@pytest.mark.asyncio
async def test_durable_run_finish_rejects_nonterminal_or_unconfirmed_transition():
    store = LifecycleStoreFake()
    record, lease = make_record_and_lease()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-1")

    with pytest.raises(ValueError, match="terminal"):
        await coordinator.finish_run(record, lease, status="running")
    with pytest.raises(ValueError, match="error code"):
        await coordinator.finish_run(record, lease, status="failed")
    with pytest.raises(ValueError, match="terminal"):
        await coordinator.finish_run(record, lease, status=[])

    store.finished = False
    with pytest.raises(DurableRunLeaseUnavailable, match="FINISH_REJECTED"):
        await coordinator.finish_run(
            record, lease, status="failed", error_code="FAILED"
        )
