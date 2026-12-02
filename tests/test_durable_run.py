from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from dang.core.durable_run import (
    DurableRunActorNotAuthorized,
    DurableRunCoordinator,
    DurableRunIdentityConflict,
    DurableRunLeaseUnavailable,
    DurableRunRecord,
    DurableRunStoreContractError,
    request_fingerprint,
)
from dang.tools.supabase_execution_persistence import RunLease, RunLeaseOutcome


class FakeDurableRunStore:
    def __init__(self, *, lease_outcome: RunLeaseOutcome = RunLeaseOutcome.ACQUIRED):
        self.records: dict[tuple[UUID, UUID], DurableRunRecord] = {}
        self.lease_outcome = lease_outcome
        self.claim_calls: list[dict] = []
        self.renew_calls: list[dict] = []
        self.release_calls: list[dict] = []
        self.complete_calls: list[dict] = []
        self.suspend_calls: list[dict] = []
        self.suspend_result = True
        self.resume_calls: list[dict] = []
        self.checkpoints: dict[UUID, dict] = {}
        self.resume_idempotency: dict[tuple[UUID, str], RunLease] = {}
        self._leases: dict[UUID, RunLease] = {}
        self._lock = asyncio.Lock()

    async def create_or_get_run(
        self, *, organization_id, actor_id, request_id, request_fingerprint
    ):
        async with self._lock:
            key = (organization_id, request_id)
            existing = self.records.get(key)
            if existing is not None:
                return existing
            record = DurableRunRecord(
                run_id=uuid4(),
                organization_id=organization_id,
                actor_id=actor_id,
                request_id=request_id,
                request_fingerprint=request_fingerprint,
                status="queued",
            )
            self.records[key] = record
            return record

    async def claim_run(self, *, organization_id, run_id, worker_id, lease_seconds):
        self.claim_calls.append({
            "organization_id": organization_id,
            "run_id": run_id,
            "worker_id": worker_id,
            "lease_seconds": lease_seconds,
        })
        token = uuid4() if self.lease_outcome == RunLeaseOutcome.ACQUIRED else None
        expiry = datetime.now(UTC) + timedelta(seconds=lease_seconds) if token else None
        lease = RunLease(
            outcome=self.lease_outcome,
            run_id=run_id,
            lease_token=token,
            worker_id=worker_id if token else None,
            expires_at=expiry,
        )
        if token is not None:
            self._leases[run_id] = lease
            for key, record in self.records.items():
                if record.organization_id == organization_id and record.run_id == run_id:
                    self.records[key] = replace(record, status="running")
                    break
        return lease

    async def renew_run_lease(
        self, *, organization_id, run_id, worker_id, lease_token, lease_seconds
    ):
        self.renew_calls.append({
            "organization_id": organization_id,
            "run_id": run_id,
            "worker_id": worker_id,
            "lease_token": lease_token,
            "lease_seconds": lease_seconds,
        })
        current = self._leases.get(run_id)
        if current is None or current.lease_token != lease_token:
            return RunLease(outcome=RunLeaseOutcome.LOST, run_id=run_id)
        renewed = RunLease(
            outcome=RunLeaseOutcome.ACQUIRED,
            run_id=run_id,
            lease_token=lease_token,
            worker_id=worker_id,
            expires_at=datetime.now(UTC) + timedelta(seconds=lease_seconds),
        )
        self._leases[run_id] = renewed
        return renewed

    async def release_run_lease(
        self, *, organization_id, run_id, worker_id, lease_token
    ):
        self.release_calls.append({
            "organization_id": organization_id,
            "run_id": run_id,
            "worker_id": worker_id,
            "lease_token": lease_token,
        })
        current = self._leases.get(run_id)
        if (
            current is None
            or current.lease_token != lease_token
            or current.worker_id != worker_id
        ):
            return False
        self._leases.pop(run_id, None)
        return True

    async def suspend_run(
        self, *, organization_id, run_id, actor_id, request_id, worker_id,
        lease_token, state, checkpoint_version, snapshot,
    ):
        self.suspend_calls.append({
            "organization_id": organization_id,
            "run_id": run_id,
            "actor_id": actor_id,
            "request_id": request_id,
            "worker_id": worker_id,
            "lease_token": lease_token,
            "state": state,
            "checkpoint_version": checkpoint_version,
            "snapshot": snapshot,
        })
        if self.suspend_result is not True:
            return False
        current = self._leases.get(run_id)
        record = self.records.get((organization_id, request_id))
        if (
            current is None
            or current.lease_token != lease_token
            or current.worker_id != worker_id
            or record is None
            or record.actor_id != actor_id
            or record.status != "running"
        ):
            return False
        self.records[(organization_id, request_id)] = replace(record, status=state)
        self.checkpoints[run_id] = snapshot
        self._leases.pop(run_id, None)
        return True

    async def resume_run(
        self, *, organization_id, run_id, actor_id, request_id, worker_id,
        lease_seconds, expected_checkpoint_version, expected_snapshot_version,
        idempotency_key,
    ):
        self.resume_calls.append({
            "organization_id": organization_id,
            "run_id": run_id,
            "actor_id": actor_id,
            "request_id": request_id,
            "worker_id": worker_id,
            "lease_seconds": lease_seconds,
            "expected_checkpoint_version": expected_checkpoint_version,
            "expected_snapshot_version": expected_snapshot_version,
            "idempotency_key": idempotency_key,
        })
        key = (organization_id, idempotency_key)
        prior = self.resume_idempotency.get(key)
        if prior is not None:
            return prior
        record_key = (organization_id, request_id)
        record = self.records.get(record_key)
        snapshot = self.checkpoints.get(run_id)
        if (
            record is None
            or record.actor_id != actor_id
            or record.status not in {"waiting_for_user", "paused"}
            or snapshot is None
            or snapshot.get("checkpoint_version") != expected_checkpoint_version
            or snapshot.get("version") != expected_snapshot_version
        ):
            return RunLease(outcome=RunLeaseOutcome.NOT_CLAIMABLE, run_id=run_id)
        token = uuid4()
        expiry = datetime.now(UTC) + timedelta(seconds=lease_seconds)
        resumed_snapshot = {
            **snapshot,
            "state": "running",
            "version": expected_snapshot_version + 1,
        }
        lease = RunLease(
            outcome=RunLeaseOutcome.ACQUIRED,
            run_id=run_id,
            lease_token=token,
            worker_id=worker_id,
            expires_at=expiry,
            checkpoint_snapshot=resumed_snapshot,
        )
        self.resume_idempotency[key] = lease
        self._leases[run_id] = lease
        self.records[record_key] = replace(record, status="running")
        self.checkpoints[run_id] = resumed_snapshot
        return lease

    async def complete_run(
        self, *, organization_id, run_id, worker_id, lease_token,
        status, error_code, result_summary,
    ):
        self.complete_calls.append({
            "organization_id": organization_id,
            "run_id": run_id,
            "worker_id": worker_id,
            "lease_token": lease_token,
            "status": status,
            "error_code": error_code,
            "result_summary": result_summary,
        })
        current = self._leases.get(run_id)
        if current is None or current.lease_token != lease_token:
            return False
        self._leases.pop(run_id, None)
        return True


def test_request_fingerprint_is_explicitly_versioned_and_stable():
    first = request_fingerprint(
        user_request="Check inventory",
        language="en",
        data_classification="internal",
    )
    second = request_fingerprint(
        user_request="Check inventory",
        language="en",
        data_classification="internal",
    )

    assert first == second
    assert first.startswith("sha256:v2:")
    digest = first.removeprefix("sha256:v2:")
    assert len(digest) == 64
    assert all(character in "0123456789abcdef" for character in digest)
    assert "Check inventory" not in first


def test_request_fingerprint_changes_when_classification_changes():
    internal = request_fingerprint(
        user_request="Check inventory",
        language="en",
        data_classification="internal",
    )
    confidential = request_fingerprint(
        user_request="Check inventory",
        language="en",
        data_classification="confidential",
    )

    assert internal != confidential


@pytest.mark.parametrize(
    ("user_request", "language", "data_classification"),
    [
        ("Count inventory", "en", "internal"),
        ("Check inventory", "fa", "internal"),
        ("Check inventory", "en", "confidential"),
    ],
)
def test_request_fingerprint_covers_all_canonical_request_dimensions(
    user_request, language, data_classification
):
    baseline = request_fingerprint(
        user_request="Check inventory",
        language="en",
        data_classification="internal",
    )
    changed = request_fingerprint(
        user_request=user_request,
        language=language,
        data_classification=data_classification,
    )

    assert changed != baseline


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"user_request": None}, "User request"),
        ({"user_request": 42}, "User request"),
        ({"language": None}, "Language"),
        ({"language": []}, "Language"),
        ({"data_classification": None}, "data classification"),
        ({"data_classification": []}, "data classification"),
    ],
)
def test_request_fingerprint_rejects_malformed_input_types(overrides, message):
    arguments = {
        "user_request": "Check inventory",
        "language": "en",
        "data_classification": "internal",
    }
    arguments.update(overrides)

    with pytest.raises(ValueError, match=message):
        request_fingerprint(**arguments)


@pytest.mark.asyncio
async def test_non_uuid_request_identity_is_rejected_before_store_access():
    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="api-1")

    with pytest.raises(ValueError, match="identity values must be UUIDs"):
        await coordinator.begin(
            organization_id="not-a-uuid",
            actor_id=uuid4(),
            request_id=uuid4(),
            user_request="Check inventory",
            language="en",
        )

    assert store.records == {}
    assert store.claim_calls == []


@pytest.mark.asyncio
async def test_malformed_record_fields_fail_closed():
    class MalformedFieldsStore(FakeDurableRunStore):
        async def create_or_get_run(
            self, *, organization_id, actor_id, request_id, request_fingerprint
        ):
            return DurableRunRecord(
                run_id=uuid4(),
                organization_id=organization_id,
                actor_id=actor_id,
                request_id=request_id,
                request_fingerprint=request_fingerprint,
                status=["queued"],
            )

    coordinator = DurableRunCoordinator(store=MalformedFieldsStore(), worker_id="api-1")

    with pytest.raises(DurableRunStoreContractError, match="RECORD_FIELDS_INVALID"):
        await coordinator.begin(
            organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
            user_request="Check inventory", language="en",
        )


@pytest.mark.asyncio
async def test_unknown_lease_outcome_fails_closed():
    class UnknownOutcomeStore(FakeDurableRunStore):
        async def claim_run(self, *, organization_id, run_id, worker_id, lease_seconds):
            return RunLease(
                outcome="acquired",
                run_id=run_id,
                lease_token=uuid4(),
                worker_id=worker_id,
                expires_at=datetime.now(UTC) + timedelta(seconds=lease_seconds),
            )

    coordinator = DurableRunCoordinator(store=UnknownOutcomeStore(), worker_id="api-1")

    with pytest.raises(DurableRunStoreContractError, match="LEASE_OUTCOME_INVALID"):
        await coordinator.begin(
            organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
            user_request="Check inventory", language="en",
        )


@pytest.mark.asyncio
async def test_malformed_store_record_fails_closed_before_lease_claim():
    class MalformedRecordStore(FakeDurableRunStore):
        async def create_or_get_run(
            self, *, organization_id, actor_id, request_id, request_fingerprint
        ):
            return {"organization_id": str(organization_id)}

    coordinator = DurableRunCoordinator(store=MalformedRecordStore(), worker_id="api-1")


    with pytest.raises(DurableRunStoreContractError, match="RECORD_INVALID"):
        await coordinator.begin(
            organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
            user_request="Check inventory", language="en",
        )


@pytest.mark.asyncio
async def test_malformed_lease_object_fails_closed():
    class MalformedLeaseStore(FakeDurableRunStore):
        async def claim_run(self, *, organization_id, run_id, worker_id, lease_seconds):
            return {"run_id": str(run_id), "outcome": "acquired"}

    coordinator = DurableRunCoordinator(store=MalformedLeaseStore(), worker_id="api-1")

    from dang.core.durable_run import DurableRunStoreContractError

    with pytest.raises(DurableRunStoreContractError, match="LEASE_INVALID"):
        await coordinator.begin(
            organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
            user_request="Check inventory", language="en",
        )


@pytest.mark.asyncio
async def test_malformed_lease_run_identity_fails_closed():
    class MalformedLeaseIdentityStore(FakeDurableRunStore):
        async def claim_run(self, *, organization_id, run_id, worker_id, lease_seconds):
            return RunLease(
                outcome=RunLeaseOutcome.ACQUIRED,
                run_id="not-a-uuid",
                lease_token=uuid4(),
                worker_id=worker_id,
                expires_at=datetime.now(UTC) + timedelta(seconds=lease_seconds),
            )

    coordinator = DurableRunCoordinator(
        store=MalformedLeaseIdentityStore(), worker_id="api-1"
    )
    from dang.core.durable_run import DurableRunStoreContractError

    with pytest.raises(DurableRunStoreContractError, match="LEASE_RUN_ID_INVALID"):
        await coordinator.begin(
            organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
            user_request="Check inventory", language="en",
        )


def test_durable_run_coordinator_rejects_non_string_worker_id():
    with pytest.raises(ValueError):
        DurableRunCoordinator(store=FakeDurableRunStore(), worker_id=None)


@pytest.mark.asyncio
async def test_begin_creates_run_and_claims_fenced_lease():
    org, actor, request_id = uuid4(), uuid4(), uuid4()
    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="api-1", lease_seconds=45)

    result = await coordinator.begin(
        organization_id=org,
        actor_id=actor,
        request_id=request_id,
        user_request="Check inventory",
        language="en",
    )

    assert result.outcome == "acquired"
    assert result.record.organization_id == org
    assert result.record.actor_id == actor
    assert result.record.request_id == request_id
    assert result.lease is not None and result.lease.lease_token is not None
    assert store.claim_calls[0]["lease_seconds"] == 45


@pytest.mark.asyncio
async def test_duplicate_same_request_reuses_run_identity():
    org, actor, request_id = uuid4(), uuid4(), uuid4()
    store = FakeDurableRunStore(lease_outcome=RunLeaseOutcome.BUSY)
    coordinator = DurableRunCoordinator(store=store, worker_id="api-1")

    first = await coordinator.begin(
        organization_id=org, actor_id=actor, request_id=request_id,
        user_request="Check inventory", language="en",
    )
    second = await coordinator.begin(
        organization_id=org, actor_id=actor, request_id=request_id,
        user_request="Check inventory", language="en",
    )

    assert first.record.run_id == second.record.run_id
    assert first.outcome == second.outcome == "busy"
    assert len(store.records) == 1


@pytest.mark.asyncio
async def test_concurrent_duplicate_requests_share_one_durable_run_identity():
    org, actor, request_id = uuid4(), uuid4(), uuid4()
    store = FakeDurableRunStore(lease_outcome=RunLeaseOutcome.BUSY)
    coordinator = DurableRunCoordinator(store=store, worker_id="api-1")

    results = await asyncio.gather(*[
        coordinator.begin(
            organization_id=org,
            actor_id=actor,
            request_id=request_id,
            user_request="Check inventory",
            language="en",
        )
        for _ in range(8)
    ])

    assert len(store.records) == 1
    assert len({result.record.run_id for result in results}) == 1
    assert all(result.outcome == "busy" for result in results)


@pytest.mark.asyncio
async def test_acquired_lease_without_fencing_token_fails_closed():
    class MissingFenceStore(FakeDurableRunStore):
        async def claim_run(self, *, organization_id, run_id, worker_id, lease_seconds):
            return RunLease(outcome=RunLeaseOutcome.ACQUIRED, run_id=run_id)

    org, actor, request_id = uuid4(), uuid4(), uuid4()
    coordinator = DurableRunCoordinator(
        store=MissingFenceStore(), worker_id="api-1"
    )

    with pytest.raises(DurableRunLeaseUnavailable):
        await coordinator.begin(
            organization_id=org,
            actor_id=actor,
            request_id=request_id,
            user_request="Check inventory",
            language="en",
        )


@pytest.mark.asyncio
async def test_same_request_id_with_changed_payload_fails_closed_before_claim():
    org, actor, request_id = uuid4(), uuid4(), uuid4()
    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="api-1")
    await coordinator.begin(
        organization_id=org, actor_id=actor, request_id=request_id,
        user_request="Check inventory", language="en",
    )

    with pytest.raises(DurableRunIdentityConflict):
        await coordinator.begin(
            organization_id=org, actor_id=actor, request_id=request_id,
            user_request="Delete inventory", language="en",
        )

    assert len(store.claim_calls) == 1


@pytest.mark.asyncio
async def test_terminal_duplicate_is_returned_without_claiming():
    org, actor, request_id = uuid4(), uuid4(), uuid4()
    store = FakeDurableRunStore()
    fingerprint = "a" * 64
    record = DurableRunRecord(
        run_id=uuid4(), organization_id=org, actor_id=actor,
        request_id=request_id, request_fingerprint=fingerprint, status="succeeded",
    )
    store.records[(org, request_id)] = record
    coordinator = DurableRunCoordinator(store=store, worker_id="api-1")

    # Supply matching input by calculating it through the public helper.
    expected = request_fingerprint(
        user_request="Check inventory", language="en", data_classification="internal",
    )
    store.records[(org, request_id)] = replace(record, request_fingerprint=expected)
    result = await coordinator.begin(
        organization_id=org, actor_id=actor, request_id=request_id,
        user_request="Check inventory", language="en",
    )

    assert result.outcome == "terminal"
    assert result.lease is None
    assert store.claim_calls == []


@pytest.mark.asyncio
async def test_unknown_run_status_is_not_claimed():
    org, actor, request_id = uuid4(), uuid4(), uuid4()
    store = FakeDurableRunStore()
    record = DurableRunRecord(
        run_id=uuid4(),
        organization_id=org,
        actor_id=actor,
        request_id=request_id,
        request_fingerprint=request_fingerprint(
            user_request="Check inventory",
            language="en",
            data_classification="internal",
        ),
        status="awaiting_approval",
    )
    store.records[(org, request_id)] = record
    coordinator = DurableRunCoordinator(store=store, worker_id="api-1")

    result = await coordinator.begin(
        organization_id=org,
        actor_id=actor,
        request_id=request_id,
        user_request="Check inventory",
        language="en",
    )

    assert result.outcome == "not_claimable"
    assert result.lease is None
    assert store.claim_calls == []


@pytest.mark.asyncio
async def test_busy_or_unclaimable_lease_never_returns_execution_token():
    org, actor, request_id = uuid4(), uuid4(), uuid4()
    for lease_outcome, expected in [
        (RunLeaseOutcome.BUSY, "busy"),
        (RunLeaseOutcome.NOT_CLAIMABLE, "not_claimable"),
        (RunLeaseOutcome.NOT_FOUND, "not_claimable"),
    ]:
        store = FakeDurableRunStore(lease_outcome=lease_outcome)
        coordinator = DurableRunCoordinator(store=store, worker_id="api-1")
        result = await coordinator.begin(
            organization_id=org, actor_id=actor, request_id=request_id,
            user_request="Check inventory", language="en",
        )
        assert result.outcome == expected
        assert result.lease is None


def test_invalid_worker_and_lease_configuration_are_rejected():
    store = FakeDurableRunStore()
    with pytest.raises(ValueError):
        DurableRunCoordinator(store=store, worker_id=" ")
    with pytest.raises(ValueError):
        DurableRunCoordinator(store=store, worker_id="api-1", lease_seconds=5)


@pytest.mark.asyncio
async def test_acquired_lease_from_different_worker_fails_closed():
    class WrongWorkerStore(FakeDurableRunStore):
        async def claim_run(self, *, organization_id, run_id, worker_id, lease_seconds):
            return RunLease(
                outcome=RunLeaseOutcome.ACQUIRED,
                run_id=run_id,
                lease_token=uuid4(),
                worker_id="unexpected-worker",
                expires_at=datetime.now(UTC) + timedelta(seconds=lease_seconds),
            )

    coordinator = DurableRunCoordinator(store=WrongWorkerStore(), worker_id="api-1")
    with pytest.raises(DurableRunLeaseUnavailable, match="FENCE_MISSING"):
        await coordinator.begin(
            organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
            user_request="Check inventory", language="en",
        )


@pytest.mark.asyncio
async def test_expired_acquired_lease_fails_closed():
    class ExpiredLeaseStore(FakeDurableRunStore):
        async def claim_run(self, *, organization_id, run_id, worker_id, lease_seconds):
            return RunLease(
                outcome=RunLeaseOutcome.ACQUIRED,
                run_id=run_id,
                lease_token=uuid4(),
                worker_id=worker_id,
                expires_at=datetime.now(UTC) - timedelta(seconds=1),
            )

    coordinator = DurableRunCoordinator(store=ExpiredLeaseStore(), worker_id="api-1")
    with pytest.raises(DurableRunLeaseUnavailable, match="ALREADY_EXPIRED"):
        await coordinator.begin(
            organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
            user_request="Check inventory", language="en",
        )


@pytest.mark.asyncio
async def test_naive_acquired_lease_expiry_fails_closed():
    class NaiveLeaseStore(FakeDurableRunStore):
        async def claim_run(self, *, organization_id, run_id, worker_id, lease_seconds):
            return RunLease(
                outcome=RunLeaseOutcome.ACQUIRED,
                run_id=run_id,
                lease_token=uuid4(),
                worker_id=worker_id,
                expires_at=datetime.now(),
            )

    coordinator = DurableRunCoordinator(store=NaiveLeaseStore(), worker_id="api-1")
    with pytest.raises(DurableRunLeaseUnavailable, match="NOT_TIMEZONE_AWARE"):
        await coordinator.begin(
            organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
            user_request="Check inventory", language="en",
        )


@pytest.mark.asyncio
async def test_existing_run_owned_by_another_actor_fails_before_claim():
    org, actor, request_id = uuid4(), uuid4(), uuid4()
    store = FakeDurableRunStore()
    await store.create_or_get_run(
        organization_id=org,
        actor_id=uuid4(),
        request_id=request_id,
        request_fingerprint=request_fingerprint(
            user_request="Check inventory",
            language="en",
            data_classification="internal",
        ),
    )
    coordinator = DurableRunCoordinator(store=store, worker_id="api-1")

    with pytest.raises(DurableRunIdentityConflict):
        await coordinator.begin(
            organization_id=org,
            actor_id=actor,
            request_id=request_id,
            user_request="Check inventory",
            language="en",
        )

    assert store.claim_calls == []


@pytest.mark.asyncio
async def test_acquired_lease_for_different_run_fails_closed():
    class WrongRunStore(FakeDurableRunStore):
        async def claim_run(self, *, organization_id, run_id, worker_id, lease_seconds):
            return RunLease(
                outcome=RunLeaseOutcome.ACQUIRED,
                run_id=uuid4(),
                lease_token=uuid4(),
                worker_id=worker_id,
                expires_at=datetime.now(UTC) + timedelta(seconds=lease_seconds),
            )

    coordinator = DurableRunCoordinator(store=WrongRunStore(), worker_id="api-1")
    with pytest.raises(DurableRunLeaseUnavailable, match="LEASE_ID_MISMATCH"):
        await coordinator.begin(
            organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
            user_request="Check inventory", language="en",
        )


@pytest.mark.asyncio
async def test_acquired_lease_with_non_uuid_token_fails_closed():
    class MalformedTokenStore(FakeDurableRunStore):
        async def claim_run(self, *, organization_id, run_id, worker_id, lease_seconds):
            return RunLease(
                outcome=RunLeaseOutcome.ACQUIRED,
                run_id=run_id,
                lease_token="not-a-uuid",
                worker_id=worker_id,
                expires_at=datetime.now(UTC) + timedelta(seconds=lease_seconds),
            )

    coordinator = DurableRunCoordinator(store=MalformedTokenStore(), worker_id="api-1")
    with pytest.raises(DurableRunLeaseUnavailable, match="FENCE_MISSING"):
        await coordinator.begin(
            organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
            user_request="Check inventory", language="en",
        )


@pytest.mark.asyncio
async def test_acquired_lease_with_non_datetime_expiry_fails_closed():
    class MalformedExpiryStore(FakeDurableRunStore):
        async def claim_run(self, *, organization_id, run_id, worker_id, lease_seconds):
            return RunLease(
                outcome=RunLeaseOutcome.ACQUIRED,
                run_id=run_id,
                lease_token=uuid4(),
                worker_id=worker_id,
                expires_at="tomorrow",
            )

    coordinator = DurableRunCoordinator(store=MalformedExpiryStore(), worker_id="api-1")
    with pytest.raises(DurableRunLeaseUnavailable, match="FENCE_MISSING"):
        await coordinator.begin(
            organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
            user_request="Check inventory", language="en",
        )


@pytest.mark.asyncio
async def test_coordinator_renews_only_the_current_fencing_lease():
    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-a")
    start = await coordinator.begin(
        organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
        user_request="Check inventory", language="en",
    )

    renewed = await coordinator.renew(start)

    assert renewed.outcome == RunLeaseOutcome.ACQUIRED
    assert renewed.lease_token == start.lease.lease_token
    assert renewed.worker_id == "worker-a"
    assert store.renew_calls[0]["lease_token"] == start.lease.lease_token


@pytest.mark.asyncio
async def test_coordinator_fails_closed_when_lease_renewal_is_lost():
    class LostLeaseStore(FakeDurableRunStore):
        async def renew_run_lease(
            self, *, organization_id, run_id, worker_id, lease_token, lease_seconds
        ):
            return RunLease(outcome=RunLeaseOutcome.LOST, run_id=run_id)

    store = LostLeaseStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-a")
    start = await coordinator.begin(
        organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
        user_request="Check inventory", language="en",
    )

    with pytest.raises(DurableRunLeaseUnavailable, match="LEASE_LOST"):
        await coordinator.renew(start)


@pytest.mark.asyncio
async def test_coordinator_completes_run_with_its_lease_and_terminal_status():
    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-a")
    start = await coordinator.begin(
        organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
        user_request="Check inventory", language="en",
    )

    await coordinator.complete(
        start, status="failed", error_code="TOOL_TIMEOUT",
    )

    assert store.complete_calls == [{
        "organization_id": start.record.organization_id,
        "run_id": start.record.run_id,
        "worker_id": "worker-a",
        "lease_token": start.lease.lease_token,
        "status": "failed",
        "error_code": "TOOL_TIMEOUT",
        "result_summary": None,
    }]
    assert start.record.run_id not in store._leases


@pytest.mark.asyncio
async def test_coordinator_rejects_completion_without_an_acquired_lease():
    store = FakeDurableRunStore(lease_outcome=RunLeaseOutcome.BUSY)
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-a")
    start = await coordinator.begin(
        organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
        user_request="Check inventory", language="en",
    )

    with pytest.raises(DurableRunLeaseUnavailable, match="LEASE_REQUIRED"):
        await coordinator.complete(start, status="succeeded")


@pytest.mark.asyncio
async def test_coordinator_rejects_success_with_error_code():
    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-a")
    start = await coordinator.begin(
        organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
        user_request="Check inventory", language="en",
    )

    with pytest.raises(ValueError, match="cannot include an error code"):
        await coordinator.complete(
            start, status="succeeded", error_code="SHOULD_NOT_BE_SET",
        )


@pytest.mark.asyncio
async def test_coordinator_releases_exact_lease_for_suspension():
    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-a")
    start = await coordinator.begin(
        organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
        user_request="Wait for approval", language="en",
    )

    await coordinator.release(start)

    assert store.release_calls == [{
        "organization_id": start.record.organization_id,
        "run_id": start.record.run_id,
        "worker_id": "worker-a",
        "lease_token": start.lease.lease_token,
    }]
    assert start.record.run_id not in store._leases


@pytest.mark.asyncio
async def test_coordinator_fails_closed_when_suspension_lease_was_lost():
    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-a")
    start = await coordinator.begin(
        organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
        user_request="Wait for approval", language="en",
    )
    store._leases.pop(start.record.run_id)

    with pytest.raises(DurableRunLeaseUnavailable, match="RELEASE_REJECTED"):
        await coordinator.release(start)


@pytest.mark.asyncio
async def test_coordinator_cannot_release_without_acquired_lease():
    store = FakeDurableRunStore(lease_outcome=RunLeaseOutcome.BUSY)
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-a")
    start = await coordinator.begin(
        organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
        user_request="Wait for approval", language="en",
    )

    with pytest.raises(DurableRunLeaseUnavailable, match="LEASE_REQUIRED"):
        await coordinator.release(start)


@pytest.mark.asyncio
async def test_suspend_atomically_persists_waiting_state_before_lease_release():
    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-a")
    start = await coordinator.begin(
        organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
        user_request="Wait for user input", language="en",
    )
    from dang.core.harness import HarnessSnapshot, HarnessState

    snapshot = HarnessSnapshot(
        run_id=start.record.run_id,
        organization_id=start.record.organization_id,
        actor_id=start.record.actor_id,
        request_id=start.record.request_id,
        state=HarnessState.WAITING_FOR_USER,
        version=1,
        checkpoint_version=1,
    )

    await coordinator.suspend(start, snapshot=snapshot)

    assert store.suspend_calls == [{
        "organization_id": start.record.organization_id,
        "run_id": start.record.run_id,
        "actor_id": start.record.actor_id,
        "request_id": start.record.request_id,
        "worker_id": "worker-a",
        "lease_token": start.lease.lease_token,
        "state": "waiting_for_user",
        "checkpoint_version": 1,
        "snapshot": snapshot.model_dump(mode="json"),
    }]
    assert store.records[(start.record.organization_id, start.record.request_id)].status == "waiting_for_user"
    assert start.record.run_id not in store._leases
    assert store.release_calls == []


@pytest.mark.asyncio
async def test_suspend_rejects_snapshot_version_outside_postgres_integer_range():
    from dang.core.harness import HarnessSnapshot, HarnessState

    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-a")
    start = await coordinator.begin(
        organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
        user_request="Wait for user input", language="en",
    )
    snapshot = HarnessSnapshot(
        run_id=start.record.run_id,
        organization_id=start.record.organization_id,
        actor_id=start.record.actor_id,
        request_id=start.record.request_id,
        state=HarnessState.WAITING_FOR_USER,
        version=2147483648,
        checkpoint_version=1,
    )

    with pytest.raises(DurableRunStoreContractError, match="SNAPSHOT_VERSION_OUT_OF_RANGE"):
        await coordinator.suspend(start, snapshot=snapshot)

    assert store.suspend_calls == []
    assert start.record.run_id in store._leases


@pytest.mark.asyncio
async def test_suspend_rejects_checkpoint_version_outside_postgres_integer_range():
    from dang.core.harness import HarnessSnapshot, HarnessState

    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-a")
    start = await coordinator.begin(
        organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
        user_request="Wait for user input", language="en",
    )
    snapshot = HarnessSnapshot(
        run_id=start.record.run_id,
        organization_id=start.record.organization_id,
        actor_id=start.record.actor_id,
        request_id=start.record.request_id,
        state=HarnessState.WAITING_FOR_USER,
        version=1,
        checkpoint_version=2147483648,
    )

    with pytest.raises(DurableRunStoreContractError, match="CHECKPOINT_VERSION_OUT_OF_RANGE"):
        await coordinator.suspend(start, snapshot=snapshot)

    assert store.suspend_calls == []
    assert start.record.run_id in store._leases


@pytest.mark.asyncio
async def test_suspended_run_cannot_be_reclaimed_by_begin_without_resume():
    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-a")
    start = await coordinator.begin(
        organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
        user_request="Wait for approval", language="en",
    )
    from dang.core.harness import HarnessSnapshot, HarnessState

    snapshot = HarnessSnapshot(
        run_id=start.record.run_id,
        organization_id=start.record.organization_id,
        actor_id=start.record.actor_id,
        request_id=start.record.request_id,
        state=HarnessState.PAUSED,
        version=1,
        checkpoint_version=1,
    )
    await coordinator.suspend(start, snapshot=snapshot)

    resumed_attempt = await coordinator.begin(
        organization_id=start.record.organization_id,
        actor_id=start.record.actor_id,
        request_id=start.record.request_id,
        user_request="Wait for approval",
        language="en",
    )

    assert resumed_attempt.outcome == "not_claimable"
    assert resumed_attempt.lease is None
    assert len(store.claim_calls) == 1


@pytest.mark.asyncio
async def test_suspend_keeps_lease_when_atomic_store_transition_is_rejected():
    store = FakeDurableRunStore()
    store.suspend_result = False
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-a")
    start = await coordinator.begin(
        organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
        user_request="Wait for user input", language="en",
    )
    from dang.core.harness import HarnessSnapshot, HarnessState

    snapshot = HarnessSnapshot(
        run_id=start.record.run_id,
        organization_id=start.record.organization_id,
        actor_id=start.record.actor_id,
        request_id=start.record.request_id,
        state=HarnessState.WAITING_FOR_USER,
        version=1,
        checkpoint_version=1,
    )

    with pytest.raises(DurableRunLeaseUnavailable, match="SUSPENSION_REJECTED"):
        await coordinator.suspend(start, snapshot=snapshot)

    assert start.record.run_id in store._leases
    assert store.records[(start.record.organization_id, start.record.request_id)].status == "running"
    assert store.release_calls == []


@pytest.mark.asyncio
async def test_suspend_rejects_checkpoint_without_new_checkpoint_version():
    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-a")
    start = await coordinator.begin(
        organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
        user_request="Wait for user input", language="en",
    )
    from dang.core.harness import HarnessSnapshot, HarnessState

    snapshot = HarnessSnapshot(
        run_id=start.record.run_id,
        organization_id=start.record.organization_id,
        actor_id=start.record.actor_id,
        request_id=start.record.request_id,
        state=HarnessState.WAITING_FOR_USER,
    )

    with pytest.raises(DurableRunStoreContractError, match="CHECKPOINT_VERSION_REQUIRED"):
        await coordinator.suspend(start, snapshot=snapshot)

    assert start.record.run_id in store._leases
    assert store.suspend_calls == []


@pytest.mark.asyncio
async def test_suspend_rejects_unversioned_harness_snapshot():
    from dang.core.harness import HarnessSnapshot, HarnessState

    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-a")
    start = await coordinator.begin(
        organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
        user_request="Wait for user input", language="en",
    )
    snapshot = HarnessSnapshot(
        run_id=start.record.run_id,
        organization_id=start.record.organization_id,
        actor_id=start.record.actor_id,
        request_id=start.record.request_id,
        state=HarnessState.WAITING_FOR_USER,
        version=0,
        checkpoint_version=1,
    )

    with pytest.raises(DurableRunStoreContractError, match="SNAPSHOT_VERSION_REQUIRED"):
        await coordinator.suspend(start, snapshot=snapshot)

    assert store.suspend_calls == []
    assert start.record.run_id in store._leases


@pytest.mark.asyncio
async def test_suspend_rejects_checkpoint_for_another_tenant_or_run():
    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-a")
    start = await coordinator.begin(
        organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
        user_request="Wait for user input", language="en",
    )
    from dang.core.harness import HarnessSnapshot, HarnessState

    snapshot = HarnessSnapshot(
        run_id=start.record.run_id,
        organization_id=uuid4(),
        actor_id=start.record.actor_id,
        request_id=start.record.request_id,
        state=HarnessState.PAUSED,
        version=1,
        checkpoint_version=1,
    )

    with pytest.raises(DurableRunStoreContractError, match="CHECKPOINT_SCOPE_MISMATCH"):
        await coordinator.suspend(start, snapshot=snapshot)

    assert start.record.run_id in store._leases
    assert store.suspend_calls == []


@pytest.mark.asyncio
async def test_resume_acquires_fresh_fence_and_uses_checkpoint_versions():
    from dang.core.harness import HarnessSnapshot, HarnessState

    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-resume")
    start = await coordinator.begin(
        organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
        user_request="Wait for user input", language="en",
    )
    snapshot = HarnessSnapshot(
        run_id=start.record.run_id,
        organization_id=start.record.organization_id,
        actor_id=start.record.actor_id,
        request_id=start.record.request_id,
        state=HarnessState.WAITING_FOR_USER,
        version=3,
        checkpoint_version=1,
    )
    await coordinator.suspend(start, snapshot=snapshot)

    resumed = await coordinator.resume(
        replace(start.record, status="waiting_for_user"),
        actor_id=start.record.actor_id,
        expected_checkpoint_version=1,
        expected_snapshot_version=3,
        idempotency_key="resume-request-1",
    )

    assert resumed.outcome == "acquired"
    assert resumed.record.status == "running"
    assert resumed.lease is not None
    assert resumed.lease.lease_token != start.lease.lease_token
    assert resumed.lease.checkpoint_snapshot["version"] == 4
    assert resumed.snapshot is not None
    assert resumed.snapshot.state.value == "running"
    assert resumed.snapshot.version == 4
    assert store.records[(start.record.organization_id, start.record.request_id)].status == "running"
    assert store.checkpoints[start.record.run_id]["state"] == "running"
    assert store.checkpoints[start.record.run_id]["version"] == 4
    assert store.resume_calls[0]["idempotency_key"] == "resume-request-1"


@pytest.mark.asyncio
async def test_resume_rejects_actor_other_than_authenticated_run_owner():
    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-resume")
    record = DurableRunRecord(
        run_id=uuid4(),
        organization_id=uuid4(),
        actor_id=uuid4(),
        request_id=uuid4(),
        request_fingerprint="sha256:v2:" + "a" * 64,
        status="paused",
    )

    with pytest.raises(DurableRunActorNotAuthorized):
        await coordinator.resume(
            record,
            actor_id=uuid4(),
            expected_checkpoint_version=1,
            expected_snapshot_version=2,
            idempotency_key="resume-request-2",
        )

    assert store.resume_calls == []


@pytest.mark.asyncio
async def test_resume_rejects_snapshot_version_outside_postgres_integer_range():
    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-resume")
    record = DurableRunRecord(
        run_id=uuid4(),
        organization_id=uuid4(),
        actor_id=uuid4(),
        request_id=uuid4(),
        request_fingerprint="sha256:v2:" + "a" * 64,
        status="paused",
    )

    with pytest.raises(ValueError, match="PostgreSQL integer range"):
        await coordinator.resume(
            record,
            actor_id=record.actor_id,
            expected_checkpoint_version=1,
            expected_snapshot_version=2147483647,
            idempotency_key="resume-overflow",
        )

    assert store.resume_calls == []


@pytest.mark.asyncio
async def test_resume_rejects_checkpoint_version_outside_postgres_integer_range():
    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-resume")
    record = DurableRunRecord(
        run_id=uuid4(),
        organization_id=uuid4(),
        actor_id=uuid4(),
        request_id=uuid4(),
        request_fingerprint="sha256:v2:" + "c" * 64,
        status="paused",
    )

    with pytest.raises(ValueError, match="PostgreSQL integer range"):
        await coordinator.resume(
            record,
            actor_id=record.actor_id,
            expected_checkpoint_version=2147483648,
            expected_snapshot_version=1,
            idempotency_key="resume-checkpoint-overflow",
        )

    assert store.resume_calls == []


@pytest.mark.asyncio
async def test_resume_does_not_use_generic_path_for_approval_waits():
    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-resume")
    record = DurableRunRecord(
        run_id=uuid4(),
        organization_id=uuid4(),
        actor_id=uuid4(),
        request_id=uuid4(),
        request_fingerprint="sha256:v2:" + "b" * 64,
        status="waiting_for_approval",
    )

    result = await coordinator.resume(
        record,
        actor_id=record.actor_id,
        expected_checkpoint_version=1,
        expected_snapshot_version=1,
        idempotency_key="resume-request-approval",
    )

    assert result.outcome == "not_claimable"
    assert store.resume_calls == []


@pytest.mark.asyncio
async def test_resume_replays_same_idempotency_key_without_new_fence():
    from dang.core.harness import HarnessSnapshot, HarnessState

    store = FakeDurableRunStore()
    coordinator = DurableRunCoordinator(store=store, worker_id="worker-resume")
    start = await coordinator.begin(
        organization_id=uuid4(), actor_id=uuid4(), request_id=uuid4(),
        user_request="Pause and resume", language="en",
    )
    snapshot = HarnessSnapshot(
        run_id=start.record.run_id,
        organization_id=start.record.organization_id,
        actor_id=start.record.actor_id,
        request_id=start.record.request_id,
        state=HarnessState.PAUSED,
        version=2,
        checkpoint_version=1,
    )
    await coordinator.suspend(start, snapshot=snapshot)
    record = replace(start.record, status="paused")

    first = await coordinator.resume(
        record,
        actor_id=record.actor_id,
        expected_checkpoint_version=1,
        expected_snapshot_version=2,
        idempotency_key="resume-replay-1",
    )
    # The caller may reload the durable row after the first response was lost;
    # it will now read "running", but the same idempotency key must replay the fence.
    second = await coordinator.resume(
        replace(record, status="running"),
        actor_id=record.actor_id,
        expected_checkpoint_version=1,
        expected_snapshot_version=2,
        idempotency_key="resume-replay-1",
    )

    assert first.lease.lease_token == second.lease.lease_token
    assert len(store.resume_idempotency) == 1


@pytest.mark.parametrize(
    ("harness_state", "durable_status"),
    [
        ("completed", "succeeded"),
        ("failed", "failed"),
        ("rejected", "blocked"),
        ("cancelled", "cancelled"),
        ("unknown_outcome", "blocked"),
    ],
)
def test_harness_terminal_states_map_to_canonical_run_statuses(
    harness_state, durable_status
):
    from dang.core.durable_run import durable_terminal_status
    from dang.core.harness import HarnessState

    assert durable_terminal_status(HarnessState(harness_state)) == durable_status


def test_nonterminal_harness_state_has_no_durable_terminal_mapping():
    from dang.core.durable_run import durable_terminal_status
    from dang.core.harness import HarnessState

    with pytest.raises(ValueError, match="not a supported terminal outcome"):
        durable_terminal_status(HarnessState.RUNNING)
