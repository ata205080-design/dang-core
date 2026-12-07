from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from dang.core.request_fingerprint import (
    AgentDataClassification,
    canonical_agent_request_fingerprint,
)
from dang.tools.supabase_execution_persistence import (
    AgentRunCreateOutcome,
    AgentRunCreateResult,
    RunLease,
    RunLeaseOutcome,
)


class DurableRunLifecycleError(RuntimeError):
    """Base error for a fail-closed durable run lifecycle."""


class DurableRunIdentityConflict(DurableRunLifecycleError):
    """A request ID was reused for a different tenant, actor, or request."""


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
    outcome: str
    record: DurableRunRecord
    lease: RunLease | None = None


class DurableRunStore(Protocol):
    """Persistence boundary for actor-bound run acceptance and lease fencing."""

    async def create_or_get_agent_run(
        self,
        *,
        organization_id: UUID,
        actor_id: UUID,
        request_id: UUID,
        request_fingerprint: str,
        fingerprint_version: int = 1,
    ) -> AgentRunCreateResult: ...

    async def claim_run(
        self,
        *,
        organization_id: UUID,
        run_id: UUID,
        worker_id: str,
        lease_seconds: int,
    ) -> RunLease: ...

    async def renew_run_lease(
        self, *, organization_id: UUID, run_id: UUID, worker_id: str,
        lease_token: UUID, lease_seconds: int,
    ) -> RunLease: ...

    async def release_run_lease(
        self, *, organization_id: UUID, run_id: UUID, worker_id: str,
        lease_token: UUID,
    ) -> bool: ...

    async def finish_agent_run(
        self, *, organization_id: UUID, run_id: UUID, worker_id: str,
        lease_token: UUID, status: str, error_code: str | None = None,
    ) -> bool: ...


_TERMINAL_STATUSES = frozenset({"succeeded", "blocked", "failed", "cancelled"})
_CLAIMABLE_STATUSES = frozenset({"queued", "running"})


def request_fingerprint(
    *,
    user_request: str,
    language: str,
    data_classification: AgentDataClassification,
    knowledge_context: str = "",
    conversation_context: str = "",
) -> str:
    """Compatibility wrapper retaining the historical version-tagged string shape."""
    if not isinstance(user_request, str) or not user_request.strip():
        raise ValueError("User request must be a non-empty string")
    if not isinstance(language, str) or not language.strip():
        raise ValueError("Language must be a non-empty string")
    if not isinstance(data_classification, str) or data_classification not in {
        "public", "internal", "confidential", "restricted"
    }:
        raise ValueError("Invalid data classification")
    _, digest = canonical_agent_request_fingerprint(
        user_request=user_request,
        language=language,
        data_classification=data_classification,
        knowledge_context=knowledge_context,
        conversation_context=conversation_context,
    )
    return f"sha256:v1:{digest}"


class DurableRunCoordinator:
    """Create/replay one actor-bound run and acquire its execution fence.

    This coordinator is a preflight only. It never dispatches tools and callers
    must not enter RAG/planning/tool execution unless outcome is acquired.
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
        if type(lease_seconds) is not int or not 15 <= lease_seconds <= 300:
            raise ValueError("Run lease duration must be between 15 and 300 seconds")
        self._store = store
        self._worker_id = worker_id.strip()
        self._lease_seconds = lease_seconds

    @staticmethod
    def _validate_record(record: object) -> DurableRunRecord:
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
        return record

    async def renew_lease(self, record: DurableRunRecord, lease: RunLease) -> RunLease:
        """Renew only the exact current lease and reject malformed/stale renewals."""
        if not isinstance(record, DurableRunRecord) or not isinstance(lease, RunLease):
            raise DurableRunStoreContractError("DURABLE_RUN_RENEWAL_INPUT_INVALID")
        if (
            lease.run_id != record.run_id
            or lease.outcome != RunLeaseOutcome.ACQUIRED
            or not isinstance(lease.lease_token, UUID)
            or lease.worker_id != self._worker_id
        ):
            raise DurableRunLeaseUnavailable("DURABLE_RUN_RENEWAL_LEASE_INVALID")
        renewed = await self._store.renew_run_lease(
            organization_id=record.organization_id,
            run_id=record.run_id,
            worker_id=self._worker_id,
            lease_token=lease.lease_token,
            lease_seconds=self._lease_seconds,
        )
        if not isinstance(renewed, RunLease):
            raise DurableRunStoreContractError("DURABLE_RUN_RENEWAL_RESPONSE_INVALID")
        if (
            renewed.run_id != record.run_id
            or renewed.outcome != RunLeaseOutcome.ACQUIRED
            or renewed.lease_token != lease.lease_token
            or renewed.worker_id != self._worker_id
            or not isinstance(renewed.expires_at, datetime)
        ):
            raise DurableRunLeaseUnavailable("DURABLE_RUN_RENEWAL_FENCE_LOST")
        if renewed.expires_at.tzinfo is None or renewed.expires_at.utcoffset() is None:
            raise DurableRunLeaseUnavailable("DURABLE_RUN_RENEWAL_EXPIRY_NOT_TIMEZONE_AWARE")
        if renewed.expires_at <= datetime.now(UTC):
            raise DurableRunLeaseUnavailable("DURABLE_RUN_RENEWAL_ALREADY_EXPIRED")
        return renewed

    async def release_lease(self, record: DurableRunRecord, lease: RunLease) -> None:
        """Release a non-terminal run lease without changing the durable run status."""
        if (
            not isinstance(record, DurableRunRecord)
            or not isinstance(lease, RunLease)
            or lease.run_id != record.run_id
            or not isinstance(lease.lease_token, UUID)
            or lease.worker_id != self._worker_id
        ):
            raise DurableRunLeaseUnavailable("DURABLE_RUN_RELEASE_LEASE_INVALID")
        released = await self._store.release_run_lease(
            organization_id=record.organization_id,
            run_id=record.run_id,
            worker_id=self._worker_id,
            lease_token=lease.lease_token,
        )
        if released is not True:
            raise DurableRunLeaseUnavailable("DURABLE_RUN_RELEASE_REJECTED")

    async def finish_run(
        self,
        record: DurableRunRecord,
        lease: RunLease,
        *,
        status: str,
        error_code: str | None = None,
    ) -> None:
        """Atomically persist a terminal state and release the exact active lease."""
        if not isinstance(status, str) or status not in {"succeeded", "blocked", "failed", "cancelled"}:
            raise ValueError("Durable Agent run status must be terminal")
        if status == "succeeded":
            if error_code is not None:
                raise ValueError("Successful Agent runs cannot include an error code")
        elif not isinstance(error_code, str) or not 1 <= len(error_code.strip()) <= 128:
            raise ValueError("Non-successful terminal Agent runs require an error code")
        if (
            not isinstance(record, DurableRunRecord)
            or not isinstance(lease, RunLease)
            or lease.run_id != record.run_id
            or not isinstance(lease.lease_token, UUID)
            or lease.worker_id != self._worker_id
        ):
            raise DurableRunLeaseUnavailable("DURABLE_RUN_FINISH_LEASE_INVALID")
        finished = await self._store.finish_agent_run(
            organization_id=record.organization_id,
            run_id=record.run_id,
            worker_id=self._worker_id,
            lease_token=lease.lease_token,
            status=status,
            error_code=error_code.strip() if error_code else None,
        )
        if finished is not True:
            raise DurableRunLeaseUnavailable("DURABLE_RUN_FINISH_REJECTED")

    async def begin(
        self,
        *,
        organization_id: UUID,
        actor_id: UUID,
        request_id: UUID,
        user_request: str,
        language: str,
        data_classification: AgentDataClassification = "internal",
        knowledge_context: str = "",
        conversation_context: str = "",
    ) -> DurableRunStart:
        identity_values = (organization_id, actor_id, request_id)
        if not all(isinstance(value, UUID) for value in identity_values):
            raise ValueError("Durable run identity values must be UUIDs")
        fingerprint_version, fingerprint = canonical_agent_request_fingerprint(
            user_request=user_request,
            language=language,
            data_classification=data_classification,
            knowledge_context=knowledge_context,
            conversation_context=conversation_context,
        )

        create_or_get = getattr(self._store, "create_or_get_agent_run", None)
        if callable(create_or_get):
            accepted = await create_or_get(
                organization_id=organization_id,
                actor_id=actor_id,
                request_id=request_id,
                request_fingerprint=fingerprint,
                fingerprint_version=fingerprint_version,
            )
            if not isinstance(accepted, AgentRunCreateResult):
                raise DurableRunStoreContractError("DURABLE_RUN_ACCEPTANCE_INVALID")
            if accepted.outcome in {
                AgentRunCreateOutcome.CONFLICT,
                AgentRunCreateOutcome.ACTOR_CONFLICT,
            }:
                raise DurableRunIdentityConflict("DURABLE_RUN_IDENTITY_CONFLICT")
            if accepted.outcome not in {
                AgentRunCreateOutcome.CREATED,
                AgentRunCreateOutcome.REPLAYED,
            } or accepted.run_id is None or accepted.status is None:
                raise DurableRunStoreContractError("DURABLE_RUN_ACCEPTANCE_FIELDS_INVALID")
            record = DurableRunRecord(
                run_id=accepted.run_id,
                organization_id=organization_id,
                actor_id=actor_id,
                request_id=request_id,
                request_fingerprint=fingerprint,
                status=accepted.status,
            )
        else:
            # Keep the original in-memory store contract usable for existing tests
            # and consumers while the Supabase adapter uses the new atomic RPC.
            legacy_create = getattr(self._store, "create_or_get_run", None)
            if not callable(legacy_create):
                raise DurableRunStoreContractError("DURABLE_RUN_CREATE_METHOD_MISSING")
            legacy_fingerprint = request_fingerprint(
                user_request=user_request,
                language=language,
                data_classification=data_classification,
                knowledge_context=knowledge_context,
                conversation_context=conversation_context,
            )
            raw_record = await legacy_create(
                organization_id=organization_id,
                actor_id=actor_id,
                request_id=request_id,
                request_fingerprint=legacy_fingerprint,
            )
            record = self._validate_record(raw_record)
            if (
                record.organization_id != organization_id
                or record.actor_id != actor_id
                or record.request_id != request_id
                or record.request_fingerprint != legacy_fingerprint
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
                raise DurableRunLeaseUnavailable(
                    "DURABLE_RUN_LEASE_EXPIRY_NOT_TIMEZONE_AWARE"
                )
            if expires_at <= datetime.now(UTC):
                raise DurableRunLeaseUnavailable("DURABLE_RUN_LEASE_ALREADY_EXPIRED")
            return DurableRunStart(outcome="acquired", record=record, lease=lease)
        if lease.outcome == RunLeaseOutcome.BUSY:
            return DurableRunStart(outcome="busy", record=record)
        return DurableRunStart(outcome="not_claimable", record=record)
