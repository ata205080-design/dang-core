from datetime import UTC, datetime
from uuid import uuid4

import pytest

from dang.privacy.queue import AccountDeletionJob
from dang.privacy.worker import (
    AccountDeletionExecutor,
    DeletionLeaseLost,
    DeletionSafetyError,
    ResourceInventory,
)


class QueueFake:
    def __init__(self, lost_at=None):
        self.heartbeats = 0
        self.lost_at = lost_at

    async def heartbeat(self, *, request_id, lease_token):
        self.heartbeats += 1
        if self.lost_at == self.heartbeats:
            return None
        return datetime.now(UTC)

    async def retry(self, **kwargs):
        return True


class AdapterFake:
    def __init__(self, key, disposition="delete", count=2, verify=True):
        self.resource_key = key
        self.disposition = disposition
        self.count = count
        self.verify_result = verify
        self.calls = []

    async def inventory(self, user_id):
        self.calls.append("inventory")
        basis = "statutory_financial_retention" if self.disposition == "retain" else None
        return ResourceInventory(self.resource_key, self.count, self.disposition, basis)

    async def delete(self, user_id, expected_count):
        self.calls.append(("delete", expected_count))
        return expected_count

    async def anonymize(self, user_id, expected_count):
        self.calls.append(("anonymize", expected_count))
        return expected_count

    async def verify(self, user_id, inventory):
        self.calls.append("verify")
        return self.verify_result


class FinalizerFake:
    def __init__(self):
        self.calls = []

    async def finalize(self, job, outcomes):
        self.calls.append((job.request_id, outcomes))


def job():
    return AccountDeletionJob(uuid4(), uuid4(), uuid4(), datetime.now(UTC), 1)


def executor(queue, adapters, finalizer=None, enabled=True):
    return AccountDeletionExecutor(
        queue=queue,
        adapters=tuple(adapters),
        required_resources=frozenset(adapter.resource_key for adapter in adapters),
        finalizer=finalizer or FinalizerFake(),
        execution_enabled=enabled,
    )


def test_executor_fails_closed_without_complete_resource_coverage():
    with pytest.raises(ValueError, match="coverage is incomplete"):
        AccountDeletionExecutor(
            queue=QueueFake(), adapters=(), required_resources=frozenset({"identity"}),
            finalizer=FinalizerFake(), execution_enabled=True,
        )


def test_executor_rejects_duplicate_resource_adapters():
    with pytest.raises(ValueError, match="unique keys"):
        AccountDeletionExecutor(
            queue=QueueFake(), adapters=(AdapterFake("profile"), AdapterFake("profile")),
            required_resources=frozenset({"profile"}), finalizer=FinalizerFake(),
        )


@pytest.mark.asyncio
async def test_execution_is_disabled_by_default_and_performs_no_mutation():
    adapter = AdapterFake("profile")
    engine = executor(QueueFake(), [adapter], enabled=False)
    with pytest.raises(DeletionSafetyError, match="disabled"):
        await engine.execute(job())
    assert adapter.calls == []


@pytest.mark.asyncio
async def test_inventory_precedes_mutation_and_verification_precedes_finalizer():
    queue, adapter, finalizer = QueueFake(), AdapterFake("profile"), FinalizerFake()
    engine = executor(queue, [adapter], finalizer)
    outcomes = await engine.execute(job())
    assert adapter.calls == ["inventory", ("delete", 2), "verify"]
    assert outcomes[0].verified is True and outcomes[0].affected == 2
    assert len(finalizer.calls) == 1
    assert queue.heartbeats == 8


@pytest.mark.asyncio
async def test_retained_financial_resource_is_never_mutated():
    adapter = AdapterFake("billing_ledger", disposition="retain", count=4)
    engine = executor(QueueFake(), [adapter])
    outcomes = await engine.execute(job())
    assert adapter.calls == ["inventory", "verify"]
    assert outcomes[0].affected == 0
    assert outcomes[0].retention_basis == "statutory_financial_retention"


@pytest.mark.asyncio
async def test_anonymize_disposition_uses_anonymize_adapter_path():
    adapter = AdapterFake("audit_events", disposition="anonymize", count=3)
    outcomes = await executor(QueueFake(), [adapter]).execute(job())
    assert adapter.calls == ["inventory", ("anonymize", 3), "verify"]
    assert outcomes[0].affected == 3


@pytest.mark.asyncio
async def test_lease_loss_stops_before_any_resource_mutation():
    adapter = AdapterFake("profile")
    queue = QueueFake(lost_at=2)
    with pytest.raises(DeletionLeaseLost):
        await executor(queue, [adapter]).execute(job())
    assert adapter.calls == ["inventory"]


@pytest.mark.asyncio
async def test_failed_verification_never_calls_finalizer():
    adapter, finalizer = AdapterFake("profile", verify=False), FinalizerFake()
    with pytest.raises(DeletionSafetyError, match="verification failed"):
        await executor(QueueFake(), [adapter], finalizer).execute(job())
    assert finalizer.calls == []


@pytest.mark.asyncio
async def test_invalid_affected_count_is_rejected():
    class BadAdapter(AdapterFake):
        async def delete(self, user_id, expected_count):
            return expected_count + 1
    with pytest.raises(DeletionSafetyError, match="affected count"):
        await executor(QueueFake(), [BadAdapter("profile")]).execute(job())


def test_retention_requires_documented_basis():
    with pytest.raises(ValueError, match="retention basis"):
        ResourceInventory("billing_ledger", 1, "retain")
