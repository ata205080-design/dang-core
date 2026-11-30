from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import ValidationError

from dang.core.harness import HarnessSnapshot, HarnessState
from dang.tools.supabase_execution_persistence import (
    RunLease,
    RunLeaseOutcome,
    SupabaseExecutionPersistence,
)


_DURABLE_TERMINAL_STATUS_BY_HARNESS_STATE: dict[
    HarnessState, Literal["succeeded", "failed", "blocked", "cancelled"]
] = {
    HarnessState.COMPLETED: "succeeded",
    HarnessState.FAILED: "failed",
    HarnessState.REJECTED: "blocked",
    HarnessState.CANCELLED: "cancelled",
    HarnessState.UNKNOWN_OUTCOME: "blocked",
}


def durable_terminal_status(state: HarnessState) -> Literal[
    "succeeded", "failed", "blocked", "cancelled"
]:
    """Map terminal Harness outcomes onto the canonical agent_runs status set.

    UNKNOWN_OUTCOME is conservatively persisted as blocked: it must never be
    represented as success or replayed as a fresh tool execution.
    """
    if (
        not isinstance(state, HarnessState)
        or state not in _DURABLE_TERMINAL_STATUS_BY_HARNESS_STATE
    ):
        raise ValueError("Harness state is not a supported terminal outcome")
    return _DURABLE_TERMINAL_STATUS_BY_HARNESS_STATE[state]


class DurableRunLifecycleError(RuntimeError):
    """Base error for a fail-closed durable run lifecycle."""


class DurableRunIdentityConflict(DurableRunLifecycleError):
    """A request ID was reused for a different tenant, actor, or request."""


class DurableRunActorNotAuthorized(DurableRunLifecycleError):
    """The actor is not an active member of the requested organization."""


class DurableRunLeaseUnavailable(DurableRunLifecycleError):
    """A run lease could not be acquired; callers must not execute tools."""


class DurableRunStoreContractError(DurableRunLifecycleError):
    """The persistence adapter returned data outside the declared contract."""


@dataclass(frozen=True)
class DurableRunRecord:
    run_id: UUID
    organization_id: UUID
    actor_id: UUID
    request_id: UUID
    request_fingerprint: str
    status: str


@dataclass(frozen=True)
class DurableRunStart:
    outcome: Literal["acquired", "busy", "terminal", "not_claimable"]
    record: DurableRunRecord
    lease: RunLease | None = None
    snapshot: HarnessSnapshot | None = None


class DurableRunStore(Protocol):
    """Persistence boundary; implementations must make create-or-get atomic.

    create_or_get_run must enforce a unique (organization_id, request_id)
    identity and persist a server-computed immutable request fingerprint.
    It must never reset an existing run's status or replace its fingerprint.
    """

    async def create_or_get_run(
        self,
        *,
        organization_id: UUID,
        actor_id: UUID,
        request_id: UUID,
        request_fingerprint: str,
    ) -> DurableRunRecord: ...

    async def renew_run_lease(
        self, *, organization_id: UUID, run_id: UUID, worker_id: str,
        lease_token: UUID, lease_seconds: int,
    ) -> RunLease: ...

    async def release_run_lease(
        self, *, organization_id: UUID, run_id: UUID, worker_id: str,
        lease_token: UUID,
    ) -> bool: ...

    async def complete_run(
        self, *, organization_id: UUID, run_id: UUID, worker_id: str,
        lease_token: UUID, status: str, error_code: str | None,
        result_summary: str | None,
    ) -> bool: ...

    async def claim_run(
        self,
        *,
        organization_id: UUID,
        run_id: UUID,
        worker_id: str,
        lease_seconds: int,
    ) -> RunLease: ...

    async def suspend_run(
        self,
        *,
        organization_id: UUID,
        run_id: UUID,
        actor_id: UUID,
        request_id: UUID,
        worker_id: str,
        lease_token: UUID,
        state: str,
        checkpoint_version: int,
        snapshot: dict,
    ) -> bool: ...

    async def resume_run(
        self,
        *,
        organization_id: UUID,
        run_id: UUID,
        actor_id: UUID,
        request_id: UUID,
        worker_id: str,
        lease_seconds: int,
        expected_checkpoint_version: int,
        expected_snapshot_version: int,
        idempotency_key: str,
    ) -> RunLease: ...


_TERMINAL_STATUSES = frozenset({"succeeded", "blocked", "failed", "cancelled"})
_CLAIMABLE_STATUSES = frozenset({"queued", "running"})


def request_fingerprint(
    *,
    user_request: str,
    language: str,
    data_classification: str,
    knowledge_context: str = "",
    conversation_context: str = "",
) -> str:
    """Hash every caller-supplied context input that can change the execution plan.

    Only the versioned digest is persisted; raw prompts and retrieved context are
    never written to the durable run identity record.
    """
    if not isinstance(user_request, str) or not user_request.strip():
        raise ValueError("User request must be a non-empty string")
    if not isinstance(language, str) or not language.strip():
        raise ValueError("Language must be a non-empty string")
    if not isinstance(data_classification, str) or data_classification not in {
        "public", "internal", "confidential", "restricted"
    }:
        raise ValueError("Invalid data classification")
    if not isinstance(knowledge_context, str):
        raise ValueError("Knowledge context must be a string")
    if not isinstance(conversation_context, str):
        raise ValueError("Conversation context must be a string")
    canonical = json.dumps(
        {
            "user_request": user_request,
            "language": language,
            "data_classification": data_classification,
            "knowledge_context": knowledge_context,
            "conversation_context": conversation_context,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"sha256:v2:{digest}"


class DurableRunCoordinator:
    """Create/load one tenant-scoped run and acquire its execution fence.

    This coordinator intentionally does not create database rows itself. The
    store adapter must implement atomic create-or-get using a verified schema.
    """

    def __init__(
        self,
        *,
        store: DurableRunStore,
        worker_id: str,
        lease_seconds: int = 60,
    ) -> None:
        if not isinstance(worker_id, str) or not 1 <= len(worker_id.strip()) <= 128:
            raise ValueError("Worker ID must contain between 1 and 128 characters")
        if not 15 <= lease_seconds <= 300:
            raise ValueError("Run lease duration must be between 15 and 300 seconds")
        self._store = store
        self._worker_id = worker_id.strip()
        self._lease_seconds = lease_seconds

    async def begin(
        self,
        *,
        organization_id: UUID,
        actor_id: UUID,
        request_id: UUID,
        user_request: str,
        language: str,
        data_classification: str = "internal",
        knowledge_context: str = "",
        conversation_context: str = "",
    ) -> DurableRunStart:
        identity_values = (organization_id, actor_id, request_id)
        if not all(isinstance(value, UUID) for value in identity_values):
            raise ValueError("Durable run identity values must be UUIDs")
        fingerprint = request_fingerprint(
            user_request=user_request,
            language=language,
            data_classification=data_classification,
            knowledge_context=knowledge_context,
            conversation_context=conversation_context,
        )
        record = await self._store.create_or_get_run(
            organization_id=organization_id,
            actor_id=actor_id,
            request_id=request_id,
            request_fingerprint=fingerprint,
        )
        if not isinstance(record, DurableRunRecord):
            raise DurableRunStoreContractError("DURABLE_RUN_RECORD_INVALID")
        if (
            not isinstance(record.run_id, UUID)
            or not isinstance(record.organization_id, UUID)
            or not isinstance(record.actor_id, UUID)
            or not isinstance(record.request_id, UUID)
            or not isinstance(record.request_fingerprint, str)
            or not isinstance(record.status, str)
        ):
            raise DurableRunStoreContractError("DURABLE_RUN_RECORD_FIELDS_INVALID")
        if (
            record.organization_id != organization_id
            or record.actor_id != actor_id
            or record.request_id != request_id
            or record.request_fingerprint != fingerprint
        ):
            raise DurableRunIdentityConflict("DURABLE_RUN_IDENTITY_CONFLICT")
        if record.status in _TERMINAL_STATUSES:
            return DurableRunStart(outcome="terminal", record=record)
        if record.status not in _CLAIMABLE_STATUSES:
            return DurableRunStart(outcome="not_claimable", record=record)
        lease = await self._store.claim_run(
            organization_id=organization_id,
            run_id=record.run_id,
            worker_id=self._worker_id,
            lease_seconds=self._lease_seconds,
        )
        if not isinstance(lease, RunLease):
            raise DurableRunStoreContractError("DURABLE_RUN_LEASE_INVALID")
        if not isinstance(lease.run_id, UUID):
            raise DurableRunStoreContractError("DURABLE_RUN_LEASE_RUN_ID_INVALID")
        if lease.run_id != record.run_id:
            raise DurableRunLeaseUnavailable("DURABLE_RUN_LEASE_ID_MISMATCH")
        if not isinstance(lease.outcome, RunLeaseOutcome):
            raise DurableRunStoreContractError("DURABLE_RUN_LEASE_OUTCOME_INVALID")
        if lease.outcome == RunLeaseOutcome.ACQUIRED:
            if (
                not isinstance(lease.lease_token, UUID)
                or lease.worker_id != self._worker_id
                or not isinstance(lease.expires_at, datetime)
            ):
                raise DurableRunLeaseUnavailable("DURABLE_RUN_LEASE_FENCE_MISSING")
            expires_at = lease.expires_at
            if expires_at.tzinfo is None or expires_at.utcoffset() is None:
                raise DurableRunLeaseUnavailable("DURABLE_RUN_LEASE_EXPIRY_NOT_TIMEZONE_AWARE")
            if expires_at <= datetime.now(UTC):
                raise DurableRunLeaseUnavailable("DURABLE_RUN_LEASE_ALREADY_EXPIRED")
            return DurableRunStart(outcome="acquired", record=record, lease=lease)
        if lease.outcome == RunLeaseOutcome.BUSY:
            return DurableRunStart(outcome="busy", record=record)
        return DurableRunStart(outcome="not_claimable", record=record)


    async def renew(self, start: DurableRunStart) -> RunLease:
        """Renew only the exact active fencing lease returned by begin()."""
        lease = start.lease
        if (
            start.outcome != "acquired"
            or lease is None
            or not isinstance(lease.lease_token, UUID)
            or lease.worker_id != self._worker_id
        ):
            raise DurableRunLeaseUnavailable("DURABLE_RUN_LEASE_REQUIRED")
        renewed = await self._store.renew_run_lease(
            organization_id=start.record.organization_id,
            run_id=start.record.run_id,
            worker_id=self._worker_id,
            lease_token=lease.lease_token,
            lease_seconds=self._lease_seconds,
        )
        if not isinstance(renewed, RunLease) or renewed.run_id != start.record.run_id:
            raise DurableRunStoreContractError("DURABLE_RUN_RENEWAL_CONTRACT_INVALID")
        if renewed.outcome != RunLeaseOutcome.ACQUIRED:
            raise DurableRunLeaseUnavailable("DURABLE_RUN_LEASE_LOST")
        if (
            renewed.lease_token != lease.lease_token
            or renewed.worker_id != self._worker_id
            or not isinstance(renewed.expires_at, datetime)
            or renewed.expires_at.tzinfo is None
            or renewed.expires_at.utcoffset() is None
            or renewed.expires_at <= datetime.now(UTC)
        ):
            raise DurableRunLeaseUnavailable("DURABLE_RUN_RENEWAL_FENCE_INVALID")
        return renewed

    async def resume(
        self,
        record: DurableRunRecord,
        *,
        actor_id: UUID,
        expected_checkpoint_version: int,
        expected_snapshot_version: int,
        idempotency_key: str,
    ) -> DurableRunStart:
        """Resume an actor-owned waiting run using a fresh fenced lease.

        The actor ID must come from verified server authentication context.
        The database independently verifies active membership and ownership.
        Approval-waiting runs are never resumed through this generic path.
        """
        if actor_id != record.actor_id:
            raise DurableRunActorNotAuthorized("DURABLE_RUN_ACTOR_NOT_AUTHORIZED")
        # A running record may be an idempotent retry of a resume whose
        # response was lost. The database checks the idempotency key before
        # evaluating the waiting-state transition and only replays its active fence.
        if record.status not in {"waiting_for_user", "paused", "running"}:
            return DurableRunStart(outcome="not_claimable", record=record)
        if (
            not isinstance(expected_checkpoint_version, int)
            or isinstance(expected_checkpoint_version, bool)
            or not 1 <= expected_checkpoint_version <= 2147483647
        ):
            raise ValueError("Checkpoint version must be in the PostgreSQL integer range")
        if (
            not isinstance(expected_snapshot_version, int)
            or isinstance(expected_snapshot_version, bool)
            or expected_snapshot_version < 0
            or expected_snapshot_version >= 2147483647
        ):
            raise ValueError("Snapshot version must be in the PostgreSQL integer range")
        if (
            not isinstance(idempotency_key, str)
            or not 1 <= len(idempotency_key.strip()) <= 200
        ):
            raise ValueError("Resume idempotency key must contain 1 to 200 characters")
        lease = await self._store.resume_run(
            organization_id=record.organization_id,
            run_id=record.run_id,
            actor_id=actor_id,
            request_id=record.request_id,
            worker_id=self._worker_id,
            lease_seconds=self._lease_seconds,
            expected_checkpoint_version=expected_checkpoint_version,
            expected_snapshot_version=expected_snapshot_version,
            idempotency_key=idempotency_key.strip(),
        )
        if not isinstance(lease, RunLease) or lease.run_id != record.run_id:
            raise DurableRunStoreContractError("DURABLE_RUN_RESUME_LEASE_INVALID")
        if lease.outcome == RunLeaseOutcome.ACQUIRED:
            if (
                not isinstance(lease.lease_token, UUID)
                or lease.worker_id != self._worker_id
                or not isinstance(lease.expires_at, datetime)
                or lease.expires_at.tzinfo is None
                or lease.expires_at.utcoffset() is None
                or lease.expires_at <= datetime.now(UTC)
            ):
                raise DurableRunLeaseUnavailable("DURABLE_RUN_RESUME_FENCE_INVALID")
            checkpoint = lease.checkpoint_snapshot
            if not isinstance(checkpoint, dict):
                raise DurableRunStoreContractError("DURABLE_RUN_RESUME_CHECKPOINT_INVALID")
            try:
                resumed_snapshot = HarnessSnapshot.model_validate(checkpoint)
            except (TypeError, ValueError, ValidationError) as exc:
                raise DurableRunStoreContractError(
                    "DURABLE_RUN_RESUME_CHECKPOINT_INVALID"
                ) from exc
            if (
                resumed_snapshot.run_id != record.run_id
                or resumed_snapshot.organization_id != record.organization_id
                or resumed_snapshot.actor_id != record.actor_id
                or resumed_snapshot.request_id != record.request_id
                or resumed_snapshot.state != HarnessState.RUNNING
                or resumed_snapshot.version != expected_snapshot_version + 1
                or resumed_snapshot.checkpoint_version != expected_checkpoint_version
            ):
                raise DurableRunStoreContractError("DURABLE_RUN_RESUME_CHECKPOINT_INVALID")
            return DurableRunStart(
                outcome="acquired",
                record=replace(record, status="running"),
                lease=lease,
                snapshot=resumed_snapshot,
            )
        if lease.outcome == RunLeaseOutcome.BUSY:
            return DurableRunStart(outcome="busy", record=record)
        return DurableRunStart(outcome="not_claimable", record=record)

    async def suspend(
        self,
        start: DurableRunStart,
        *,
        snapshot: HarnessSnapshot,
    ) -> None:
        """Atomically persist the waiting state/checkpoint and release its lease.

        A checkpoint-only write followed by a separate lease release is unsafe:
        the run row would remain claimable as running. The store must perform
        the checkpoint, waiting-status transition, and exact-token lease release
        in one database transaction.
        """
        lease = start.lease
        if (
            start.outcome != "acquired"
            or lease is None
            or not isinstance(lease.lease_token, UUID)
            or lease.worker_id != self._worker_id
        ):
            raise DurableRunLeaseUnavailable("DURABLE_RUN_LEASE_REQUIRED")
        if (
            snapshot.run_id != start.record.run_id
            or snapshot.organization_id != start.record.organization_id
            or snapshot.actor_id != start.record.actor_id
            or snapshot.request_id != start.record.request_id
        ):
            raise DurableRunStoreContractError("DURABLE_RUN_CHECKPOINT_SCOPE_MISMATCH")
        if snapshot.state not in {
            HarnessState.WAITING_FOR_APPROVAL,
            HarnessState.WAITING_FOR_USER,
            HarnessState.PAUSED,
        }:
            raise DurableRunStoreContractError("DURABLE_RUN_CHECKPOINT_NOT_SUSPENDED")
        if snapshot.checkpoint_version < 1:
            raise DurableRunStoreContractError("DURABLE_RUN_CHECKPOINT_VERSION_REQUIRED")
        if snapshot.checkpoint_version > 2147483647:
            raise DurableRunStoreContractError("DURABLE_RUN_CHECKPOINT_VERSION_OUT_OF_RANGE")
        if snapshot.version < 1:
            raise DurableRunStoreContractError("DURABLE_RUN_SNAPSHOT_VERSION_REQUIRED")
        if snapshot.version > 2147483647:
            raise DurableRunStoreContractError("DURABLE_RUN_SNAPSHOT_VERSION_OUT_OF_RANGE")
        saved = await self._store.suspend_run(
            organization_id=start.record.organization_id,
            run_id=start.record.run_id,
            actor_id=start.record.actor_id,
            request_id=start.record.request_id,
            worker_id=self._worker_id,
            lease_token=lease.lease_token,
            state=snapshot.state.value,
            checkpoint_version=snapshot.checkpoint_version,
            snapshot=snapshot.model_dump(mode="json"),
        )
        if saved is not True:
            raise DurableRunLeaseUnavailable("DURABLE_RUN_SUSPENSION_REJECTED")

    async def release(self, start: DurableRunStart) -> None:
        """Relinquish the exact lease after a durable suspension checkpoint is saved.

        This does not persist a waiting/paused state. Callers must save the
        tenant-scoped checkpoint and waiting metadata first, then release. A
        failed or stale release is treated as a lost execution fence.
        """
        lease = start.lease
        if (
            start.outcome != "acquired"
            or lease is None
            or not isinstance(lease.lease_token, UUID)
            or lease.worker_id != self._worker_id
        ):
            raise DurableRunLeaseUnavailable("DURABLE_RUN_LEASE_REQUIRED")
        released = await self._store.release_run_lease(
            organization_id=start.record.organization_id,
            run_id=start.record.run_id,
            worker_id=self._worker_id,
            lease_token=lease.lease_token,
        )
        if released is not True:
            raise DurableRunLeaseUnavailable("DURABLE_RUN_LEASE_RELEASE_REJECTED")

    async def complete(
        self,
        start: DurableRunStart,
        *,
        status: Literal["succeeded", "failed", "blocked", "cancelled"],
        error_code: str | None = None,
        result_summary: str | None = None,
    ) -> None:
        """Persist a terminal state and release its lease atomically."""
        lease = start.lease
        if (
            start.outcome != "acquired"
            or lease is None
            or not isinstance(lease.lease_token, UUID)
            or lease.worker_id != self._worker_id
        ):
            raise DurableRunLeaseUnavailable("DURABLE_RUN_LEASE_REQUIRED")
        if status not in {"succeeded", "failed", "blocked", "cancelled"}:
            raise ValueError(
                "Durable run completion status must be succeeded, failed, blocked, or cancelled"
            )
        if status == "succeeded" and error_code is not None:
            raise ValueError("Successful durable run cannot include an error code")
        if status != "succeeded" and (
            not isinstance(error_code, str) or not error_code.strip()
        ):
            raise ValueError("Non-successful durable run requires an error code")
        completed = await self._store.complete_run(
            organization_id=start.record.organization_id,
            run_id=start.record.run_id,
            worker_id=self._worker_id,
            lease_token=lease.lease_token,
            status=status,
            error_code=error_code,
            result_summary=result_summary,
        )
        if completed is not True:
            raise DurableRunLeaseUnavailable("DURABLE_RUN_COMPLETION_REJECTED")



class SupabaseDurableRunStore:
    """Map the reviewed Supabase RPC contract onto the DurableRunStore protocol."""

    def __init__(self, persistence: SupabaseExecutionPersistence) -> None:
        self._persistence = persistence

    async def create_or_get_run(
        self, *, organization_id: UUID, actor_id: UUID, request_id: UUID,
        request_fingerprint: str,
    ) -> DurableRunRecord:
        payload = await self._persistence.create_or_get_run(
            organization_id=organization_id,
            actor_id=actor_id,
            request_id=request_id,
            request_fingerprint=request_fingerprint,
        )
        outcome = payload.get("outcome")
        if outcome == "conflict":
            raise DurableRunIdentityConflict("DURABLE_RUN_IDENTITY_CONFLICT")
        if outcome == "forbidden":
            raise DurableRunActorNotAuthorized("DURABLE_RUN_ACTOR_NOT_AUTHORIZED")
        if outcome != "created" and outcome != "replayed":
            raise DurableRunStoreContractError("DURABLE_RUN_CREATE_OUTCOME_INVALID")
        try:
            return DurableRunRecord(
                run_id=UUID(str(payload["run_id"])),
                organization_id=UUID(str(payload["organization_id"])),
                actor_id=UUID(str(payload["actor_id"])),
                request_id=UUID(str(payload["request_id"])),
                request_fingerprint=str(payload["request_fingerprint"]),
                status=str(payload["status"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise DurableRunStoreContractError(
                "DURABLE_RUN_CREATE_RECORD_MALFORMED"
            ) from exc

    async def renew_run_lease(
        self, *, organization_id: UUID, run_id: UUID, worker_id: str,
        lease_token: UUID, lease_seconds: int,
    ) -> RunLease:
        return await self._persistence.renew_run_lease(
            organization_id=organization_id,
            run_id=run_id,
            worker_id=worker_id,
            lease_token=lease_token,
            lease_seconds=lease_seconds,
        )

    async def complete_run(
        self, *, organization_id: UUID, run_id: UUID, worker_id: str,
        lease_token: UUID, status: str, error_code: str | None,
        result_summary: str | None,
    ) -> bool:
        return await self._persistence.complete_run(
            organization_id=organization_id,
            run_id=run_id,
            worker_id=worker_id,
            lease_token=lease_token,
            status=status,
            error_code=error_code,
            result_summary=result_summary,
        )

    async def release_run_lease(
        self, *, organization_id: UUID, run_id: UUID, worker_id: str,
        lease_token: UUID,
    ) -> bool:
        return await self._persistence.release_run_lease(
            organization_id=organization_id,
            run_id=run_id,
            worker_id=worker_id,
            lease_token=lease_token,
        )

    async def claim_run(
        self, *, organization_id: UUID, run_id: UUID, worker_id: str,
        lease_seconds: int,
    ) -> RunLease:
        return await self._persistence.claim_run(
            organization_id=organization_id,
            run_id=run_id,
            worker_id=worker_id,
            lease_seconds=lease_seconds,
        )

    async def suspend_run(
        self,
        *,
        organization_id: UUID,
        run_id: UUID,
        actor_id: UUID,
        request_id: UUID,
        worker_id: str,
        lease_token: UUID,
        state: str,
        checkpoint_version: int,
        snapshot: dict,
    ) -> bool:
        return await self._persistence.suspend_run(
            organization_id=organization_id,
            run_id=run_id,
            actor_id=actor_id,
            request_id=request_id,
            worker_id=worker_id,
            lease_token=lease_token,
            state=state,
            checkpoint_version=checkpoint_version,
            snapshot=snapshot,
        )

    async def resume_run(
        self,
        *,
        organization_id: UUID,
        run_id: UUID,
        actor_id: UUID,
        request_id: UUID,
        worker_id: str,
        lease_seconds: int,
        expected_checkpoint_version: int,
        expected_snapshot_version: int,
        idempotency_key: str,
    ) -> RunLease:
        return await self._persistence.resume_run(
            organization_id=organization_id,
            run_id=run_id,
            actor_id=actor_id,
            request_id=request_id,
            worker_id=worker_id,
            lease_seconds=lease_seconds,
            expected_checkpoint_version=expected_checkpoint_version,
            expected_snapshot_version=expected_snapshot_version,
            idempotency_key=idempotency_key,
        )
