from datetime import UTC, datetime
from uuid import uuid4

import pytest

from dang.privacy.manifest import USER_DELETION_REQUIRED_RESOURCES, USER_DELETION_RESOURCE_ORDER
from dang.privacy.queue import AccountDeletionJob
from dang.privacy.worker import (
    AccountDeletionExecutor,
    DeletionLeaseLost,
    DeletionSafetyError,
    ResourceInventory,
)


class QueueFake:
    def __init__(self, lost_at=None, claimed_job=None):
        self.heartbeats = 0
        self.lost_at = lost_at
        self.claimed_job = claimed_job
        self.retries = []
        self.recoveries = 0
        self.completions = 0
        self.preflight_blockers = ()

    async def preflight(self, user_id):
        return self.preflight_blockers

    async def recover_finalized(self):
        self.recoveries += 1
        return 0

    async def complete_finalization(self, *, request_id, lease_token):
        self.completions += 1
        return True

    async def claim(self):
        return self.claimed_job

    async def retry(self, **kwargs):
        self.retries.append(kwargs)
        return True

    async def heartbeat(self, *, request_id, lease_token):
        self.heartbeats += 1
        if self.lost_at == self.heartbeats:
            return None
        return datetime.now(UTC)


class AdapterFake:
    def __init__(self, key, disposition="delete", count=2, verify=True, block_reason=None):
        self.resource_key = key
        self.disposition = disposition
        self.count = count
        self.verify_result = verify
        self.block_reason = block_reason
        self.calls = []

    async def inventory(self, user_id):
        self.calls.append("inventory")
        basis = "security_audit_retention" if self.disposition == "retain" else None
        return ResourceInventory(self.resource_key, self.count, self.disposition, basis, self.block_reason)

    async def delete(self, job, expected_count):
        self.calls.append(("delete", expected_count))
        return expected_count

    async def anonymize(self, job, expected_count):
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
    adapters = list(adapters)
    supplied_keys = {adapter.resource_key for adapter in adapters}
    for key in sorted(USER_DELETION_REQUIRED_RESOURCES - supplied_keys):
        adapters.append(AdapterFake(key, disposition="retain", count=0))
    return AccountDeletionExecutor(
        queue=queue,
        adapters=tuple(adapters),
        required_resources=USER_DELETION_REQUIRED_RESOURCES,
        finalizer=finalizer or FinalizerFake(),
        execution_enabled=enabled,
    )


def test_executor_fails_closed_without_complete_resource_coverage():
    with pytest.raises(ValueError, match="coverage is incomplete"):
        AccountDeletionExecutor(
            queue=QueueFake(), adapters=(), required_resources=USER_DELETION_REQUIRED_RESOURCES,
            finalizer=FinalizerFake(), execution_enabled=True,
        )


def test_executor_rejects_duplicate_resource_adapters():
    with pytest.raises(ValueError, match="unique keys"):
        AccountDeletionExecutor(
            queue=QueueFake(), adapters=(AdapterFake("profile"), AdapterFake("profile")),
            required_resources=USER_DELETION_REQUIRED_RESOURCES, finalizer=FinalizerFake(),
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
    profile_outcome = next(item for item in outcomes if item.resource_key == "profile")
    assert profile_outcome.verified is True and profile_outcome.affected == 2
    assert len(finalizer.calls) == 1
    assert tuple(item.resource_key for item in outcomes) == USER_DELETION_RESOURCE_ORDER
    assert queue.heartbeats == 54


@pytest.mark.asyncio
async def test_retained_financial_resource_is_never_mutated():
    adapter = AdapterFake("audit_actor_attribution", disposition="retain", count=4)
    engine = executor(QueueFake(), [adapter])
    outcomes = await engine.execute(job())
    assert adapter.calls == ["inventory", "verify"]
    outcome = next(item for item in outcomes if item.resource_key == "audit_actor_attribution")
    assert outcome.affected == 0
    assert outcome.retention_basis == "security_audit_retention"


@pytest.mark.asyncio
async def test_anonymize_disposition_uses_anonymize_adapter_path():
    adapter = AdapterFake("audit_actor_attribution", disposition="anonymize", count=3)
    outcomes = await executor(QueueFake(), [adapter]).execute(job())
    assert adapter.calls == ["inventory", ("anonymize", 3), "verify"]
    audit_outcome = next(item for item in outcomes if item.resource_key == "audit_actor_attribution")
    assert audit_outcome.affected == 3


@pytest.mark.asyncio
async def test_lease_loss_stops_before_any_resource_mutation():
    adapter = AdapterFake("profile")
    queue = QueueFake(lost_at=2)
    with pytest.raises(DeletionLeaseLost):
        await executor(queue, [adapter]).execute(job())
    assert adapter.calls == []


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


@pytest.mark.asyncio
async def test_process_one_claims_and_executes_exactly_one_job():
    claimed = job()
    queue = QueueFake(claimed_job=claimed)
    adapter = AdapterFake("profile")
    outcomes = await executor(queue, [adapter]).process_one()
    assert outcomes is not None and outcomes[0].verified
    assert adapter.calls == ["inventory", ("delete", 2), "verify"]


@pytest.mark.asyncio
async def test_process_one_routes_verification_failure_to_manual_review():
    claimed = job()
    queue = QueueFake(claimed_job=claimed)
    engine = executor(queue, [AdapterFake("profile", verify=False)])
    with pytest.raises(DeletionSafetyError):
        await engine.process_one()
    assert queue.retries == [{
        "request_id": claimed.request_id,
        "lease_token": claimed.lease_token,
        "error_code": "SAFETY_CHECK_FAILED",
        "retryable": False,
    }]


@pytest.mark.asyncio
async def test_process_one_does_not_retry_after_lease_loss():
    claimed = job()
    queue = QueueFake(lost_at=1, claimed_job=claimed)
    with pytest.raises(DeletionLeaseLost):
        await executor(queue, [AdapterFake("profile")]).process_one()
    assert queue.retries == []


@pytest.mark.asyncio
async def test_process_one_returns_none_when_queue_is_empty():
    queue = QueueFake()
    assert await executor(queue, [AdapterFake("profile")]).process_one() is None


@pytest.mark.asyncio
async def test_process_one_schedules_bounded_retry_for_resource_timeout():
    claimed = job()
    queue = QueueFake(claimed_job=claimed)

    class TimeoutAdapter(AdapterFake):
        async def delete(self, user_id, expected_count):
            raise TimeoutError

    with pytest.raises(TimeoutError):
        await executor(queue, [TimeoutAdapter("profile")]).process_one()
    assert queue.retries == [{
        "request_id": claimed.request_id,
        "lease_token": claimed.lease_token,
        "error_code": "RESOURCE_STEP_TIMEOUT",
        "retryable": True,
    }]


@pytest.mark.asyncio
async def test_process_one_schedules_bounded_retry_for_transient_adapter_error():
    claimed = job()
    queue = QueueFake(claimed_job=claimed)

    class TransientAdapter(AdapterFake):
        async def inventory(self, user_id):
            raise RuntimeError("temporary backend outage")

    with pytest.raises(RuntimeError, match="temporary backend outage"):
        await executor(queue, [TransientAdapter("profile")]).process_one()
    assert queue.retries == [{
        "request_id": claimed.request_id,
        "lease_token": claimed.lease_token,
        "error_code": "RESOURCE_ADAPTER_ERROR",
        "retryable": True,
    }]


@pytest.mark.asyncio
async def test_blocked_precondition_stops_all_mutations_after_full_inventory():
    blocked = AdapterFake(
        "organization_ownership", disposition="block", count=1,
        block_reason="sole_owner_transfer_required",
    )
    profile = AdapterFake("profile")
    finalizer = FinalizerFake()
    engine = executor(QueueFake(), [profile, blocked], finalizer)
    with pytest.raises(DeletionSafetyError, match="organization_ownership"):
        await engine.execute(job())
    assert blocked.calls == ["inventory"]
    assert profile.calls == ["inventory"]
    assert finalizer.calls == []


def test_blocked_resource_requires_a_documented_reason():
    with pytest.raises(ValueError, match="blocking reason"):
        ResourceInventory("organization_ownership", 1, "block")


@pytest.mark.asyncio
async def test_process_one_recovers_orphaned_auth_finalization_before_claim():
    claimed = job()
    queue = QueueFake(claimed_job=claimed)
    adapter = AdapterFake("profile")
    outcomes = await executor(queue, [adapter]).process_one()
    assert outcomes is not None
    assert queue.recoveries == 1
    assert queue.completions == 1


@pytest.mark.asyncio
async def test_failed_terminal_commit_leaves_request_for_recovery():
    claimed = job()
    queue = QueueFake(claimed_job=claimed)
    async def failed_completion(*, request_id, lease_token):
        queue.completions += 1
        return False
    queue.complete_finalization = failed_completion
    with pytest.raises(DeletionLeaseLost, match="finalization could not be committed"):
        await executor(queue, [AdapterFake("profile")]).process_one()
    assert queue.recoveries == 1
    assert queue.completions == 1


@pytest.mark.asyncio
async def test_database_preflight_blocker_stops_before_resource_inventory():
    queue = QueueFake()
    queue.preflight_blockers = ("ORGANIZATION_CONVERSATION_HANDOFF_REQUIRED",)
    adapter = AdapterFake("profile")
    with pytest.raises(DeletionSafetyError, match="ORGANIZATION_CONVERSATION_HANDOFF_REQUIRED"):
        await executor(queue, [adapter]).execute(job())
    assert adapter.calls == []


@pytest.mark.asyncio
async def test_process_one_routes_database_preflight_blocker_to_manual_review():
    claimed = job()
    queue = QueueFake(claimed_job=claimed)
    queue.preflight_blockers = ("ORGANIZATION_LAST_OWNER_TRANSFER_REQUIRED",)
    with pytest.raises(DeletionSafetyError, match="ORGANIZATION_LAST_OWNER_TRANSFER_REQUIRED"):
        await executor(queue, [AdapterFake("profile")]).process_one()
    assert queue.retries == [{
        "request_id": claimed.request_id,
        "lease_token": claimed.lease_token,
        "error_code": "SAFETY_CHECK_FAILED",
        "retryable": False,
    }]


def test_executor_rejects_a_caller_supplied_partial_resource_manifest():
    with pytest.raises(ValueError, match="exactly match the reviewed user-deletion manifest"):
        AccountDeletionExecutor(
            queue=QueueFake(), adapters=(AdapterFake("profile"),),
            required_resources=frozenset({"profile"}), finalizer=FinalizerFake(),
            execution_enabled=True,
        )

@pytest.mark.asyncio
async def test_retry_after_worker_crash_post_mutation_reinventories_and_verifies_without_duplicate_delete():
    class StatefulAdapter(AdapterFake):
        def __init__(self):
            super().__init__("profile", count=2)
            self.remaining = 2

        async def inventory(self, user_id):
            self.calls.append("inventory")
            return ResourceInventory(self.resource_key, self.remaining, "delete")

        async def delete(self, deletion_job, expected_count):
            self.calls.append(("delete", expected_count))
            self.remaining = 0
            return expected_count

        async def verify(self, user_id, inventory):
            self.calls.append("verify")
            return self.remaining == 0

    adapter = StatefulAdapter()
    first_queue = QueueFake(lost_at=24)
    first_worker = executor(first_queue, [adapter])
    with pytest.raises(DeletionLeaseLost, match="after a resource step"):
        await first_worker.execute(job())

    # The database mutation committed, but the worker lost its lease before
    # recording the step outcome. A replacement worker must observe zero rows.
    assert adapter.remaining == 0
    assert adapter.calls == ["inventory", ("delete", 2)]

    second_queue = QueueFake()
    second_finalizer = FinalizerFake()
    second_worker = executor(second_queue, [adapter], second_finalizer)
    retry_outcomes = await second_worker.execute(job())

    assert adapter.calls == ["inventory", ("delete", 2), "inventory", "verify"]
    profile = next(item for item in retry_outcomes if item.resource_key == "profile")
    assert profile.inventoried == 0
    assert profile.affected == 0
    assert profile.verified is True
    assert len(second_finalizer.calls) == 1

