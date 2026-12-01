from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from dataclasses import dataclass, replace
from typing import ClassVar, Protocol
from uuid import UUID

from dang.core.harness import HarnessSnapshot
from dang.core.harness_persistence import (
    HarnessPersistenceError,
    SupabaseHarnessCheckpointStore,
)
from dang.tools.recovery import RecoveryAction, RecoveryPlan, RunRecoveryCoordinator
from dang.tools.supabase_execution_persistence import (
    RunLease,
    RunLeaseOutcome,
    SupabaseExecutionPersistence,
)


class RecoveryActionHandler(Protocol):
    async def handle(self, *, plan: RecoveryPlan, lease: RunLease) -> str: ...


class HarnessAwareRecoveryActionHandler(Protocol):
    async def handle_with_harness(
        self,
        *,
        plan: RecoveryPlan,
        lease: RunLease,
        harness_snapshot: HarnessSnapshot,
    ) -> str: ...


@dataclass(frozen=True)
class RecoveryWorkerResult:
    outcome: str
    plan: RecoveryPlan | None = None
    detail: str = ""
    harness_snapshot: HarnessSnapshot | None = None


class LeaseRenewalError(RuntimeError):
    """Base error for a recovery worker that cannot confirm lease ownership."""


class LeaseOwnershipLost(LeaseRenewalError):
    """The database explicitly rejected renewal of the current fencing token."""


class LeaseRenewalUnconfirmed(LeaseRenewalError):
    """The worker could not reach a conclusive lease-renewal result."""


class RecoveryWorker:
    """Claims one run and renews its lease while recovery work is in progress."""

    _DELEGATABLE_ACTIONS: ClassVar[frozenset[RecoveryAction]] = frozenset(
        {
            RecoveryAction.START_PENDING_STEP,
            RecoveryAction.VERIFY_EXTERNAL_RESULT,
            RecoveryAction.CONTINUE_AFTER_COMPLETED,
        }
    )

    def __init__(
        self,
        *,
        persistence: SupabaseExecutionPersistence,
        coordinator: RunRecoveryCoordinator,
        handler: RecoveryActionHandler,
        worker_id: str,
        lease_seconds: int = 60,
        heartbeat_interval_seconds: float | None = None,
        checkpoint_store: SupabaseHarnessCheckpointStore | None = None,
    ) -> None:
        if not 1 <= len(worker_id.strip()) <= 128:
            raise ValueError("Worker ID must contain between 1 and 128 characters")
        if not 15 <= lease_seconds <= 300:
            raise ValueError("Run lease duration must be between 15 and 300 seconds")
        heartbeat_interval = (
            heartbeat_interval_seconds
            if heartbeat_interval_seconds is not None
            else lease_seconds / 3
        )
        if not 0 < heartbeat_interval < lease_seconds:
            raise ValueError("Heartbeat interval must be positive and shorter than the lease")
        self._persistence = persistence
        self._coordinator = coordinator
        self._handler = handler
        self._worker_id = worker_id.strip()
        self._lease_seconds = lease_seconds
        self._heartbeat_interval = heartbeat_interval
        self._checkpoint_store = checkpoint_store

    @staticmethod
    def _validate_owned_lease(
        lease: RunLease, *, run_id: UUID, worker_id: str
    ) -> None:
        if (
            lease.outcome != RunLeaseOutcome.ACQUIRED
            or lease.run_id != run_id
            or lease.worker_id != worker_id
            or not isinstance(lease.lease_token, UUID)
            or not isinstance(lease.expires_at, datetime)
        ):
            raise LeaseRenewalUnconfirmed("Acquired run lease response is incomplete or mismatched")
        if lease.expires_at.tzinfo is None or lease.expires_at.utcoffset() is None:
            raise LeaseRenewalUnconfirmed("Run lease expiry is not timezone-aware")
        if lease.expires_at <= datetime.now(UTC):
            raise LeaseRenewalUnconfirmed("Run lease is already expired")

    async def _inspect_and_handle(
        self, *, organization_id: UUID, run_id: UUID, lease: RunLease
    ) -> RecoveryWorkerResult:
        plan = await self._coordinator.inspect(
            organization_id=organization_id,
            run_id=run_id,
        )
        plan = replace(plan, organization_id=organization_id)
        harness_snapshot = None
        if self._checkpoint_store is not None:
            try:
                harness_snapshot = await self._checkpoint_store.load_latest(
                    organization_id=organization_id,
                    run_id=run_id,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - fail closed for every store failure
                # Any checkpoint-store failure is a hard stop: never fall back to
                # legacy execution when durable state could not be verified.
                error_code = (
                    str(exc)
                    if isinstance(exc, HarnessPersistenceError)
                    else "HARNESS_CHECKPOINT_STORE_UNAVAILABLE"
                )
                return RecoveryWorkerResult(
                    outcome="blocked_checkpoint",
                    plan=plan,
                    detail=error_code,
                )

        if plan.action not in self._DELEGATABLE_ACTIONS:
            return RecoveryWorkerResult(
                outcome="deferred",
                plan=plan,
                detail=(
                    "This recovery state is observational, approval-gated, "
                    "ambiguous, or unsafe for automatic execution"
                ),
                harness_snapshot=harness_snapshot,
            )

        if harness_snapshot is not None:
            handler = getattr(self._handler, "handle_with_harness", None)
            if handler is None:
                return RecoveryWorkerResult(
                    outcome="deferred",
                    plan=plan,
                    detail=(
                        "A durable Harness checkpoint was restored, but the configured "
                        "recovery handler cannot consume it; execution was not resumed"
                    ),
                    harness_snapshot=harness_snapshot,
                )
            detail = await handler(
                plan=plan,
                lease=lease,
                harness_snapshot=harness_snapshot,
            )
        else:
            detail = await self._handler.handle(plan=plan, lease=lease)
        outcome = "deferred" if detail.startswith("deferred:") else "handled"
        return RecoveryWorkerResult(
            outcome=outcome,
            plan=plan,
            detail=detail,
            harness_snapshot=harness_snapshot,
        )

    async def _renew_while_running(
        self,
        *,
        organization_id: UUID,
        run_id: UUID,
        lease: RunLease,
        operation: asyncio.Task[RecoveryWorkerResult],
    ) -> None:
        if lease.lease_token is None:
            raise LeaseRenewalUnconfirmed("Lease fencing token is unavailable")

        while True:
            await asyncio.sleep(self._heartbeat_interval)
            try:
                renewed = await self._persistence.renew_run_lease(
                    organization_id=organization_id,
                    run_id=run_id,
                    worker_id=self._worker_id,
                    lease_token=lease.lease_token,
                    lease_seconds=self._lease_seconds,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                operation.cancel()
                raise LeaseRenewalUnconfirmed(
                    "Run lease renewal could not be confirmed"
                ) from exc

            if renewed.outcome != RunLeaseOutcome.ACQUIRED:
                operation.cancel()
                raise LeaseOwnershipLost(
                    "Database rejected renewal of the current run lease"
                )
            try:
                self._validate_owned_lease(
                    renewed,
                    run_id=run_id,
                    worker_id=self._worker_id,
                )
                if renewed.lease_token != lease.lease_token:
                    raise LeaseRenewalUnconfirmed(
                        "Renewed lease fencing token changed unexpectedly"
                    )
            except LeaseRenewalUnconfirmed:
                operation.cancel()
                raise

    async def _run_with_heartbeat(
        self, *, organization_id: UUID, run_id: UUID, lease: RunLease
    ) -> RecoveryWorkerResult:
        operation = asyncio.create_task(
            self._inspect_and_handle(
                organization_id=organization_id,
                run_id=run_id,
                lease=lease,
            )
        )
        heartbeat = asyncio.create_task(
            self._renew_while_running(
                organization_id=organization_id,
                run_id=run_id,
                lease=lease,
                operation=operation,
            )
        )
        try:
            done, _ = await asyncio.wait(
                {operation, heartbeat},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if heartbeat in done:
                error = heartbeat.exception()
                if isinstance(error, LeaseRenewalError):
                    raise error
                if error is not None:
                    raise LeaseRenewalUnconfirmed(
                        "Run lease heartbeat failed unexpectedly"
                    ) from error
                raise LeaseRenewalUnconfirmed(
                    "Run lease heartbeat stopped unexpectedly"
                )
            return await operation
        finally:
            for task in (operation, heartbeat):
                if not task.done():
                    task.cancel()
            await asyncio.gather(operation, heartbeat, return_exceptions=True)

    async def run_once(
        self, *, organization_id: UUID, run_id: UUID
    ) -> RecoveryWorkerResult:
        lease = await self._persistence.claim_run(
            organization_id=organization_id,
            run_id=run_id,
            worker_id=self._worker_id,
            lease_seconds=self._lease_seconds,
        )
        if lease.outcome != RunLeaseOutcome.ACQUIRED:
            return RecoveryWorkerResult(
                outcome=lease.outcome.value,
                detail="Run was not claimed; no recovery action was attempted",
            )
        self._validate_owned_lease(
            lease,
            run_id=run_id,
            worker_id=self._worker_id,
        )

        try:
            result = await self._run_with_heartbeat(
                organization_id=organization_id,
                run_id=run_id,
                lease=lease,
            )
        except LeaseOwnershipLost:
            # The lease may already belong to another worker. Never release it.
            return RecoveryWorkerResult(
                outcome="lease_lost",
                detail=(
                    "Database rejected lease renewal; recovery stopped. "
                    "Observe the external execution before considering a retry."
                ),
            )
        except LeaseRenewalUnconfirmed:
            # A timeout is ambiguous: releasing could let another worker repeat
            # an external side effect that cancellation did not actually stop.
            # Leave the lease to expire naturally instead.
            return RecoveryWorkerResult(
                outcome="lease_unconfirmed",
                detail=(
                    "Lease renewal could not be confirmed; recovery stopped. "
                    "The lease was left to expire; observe the external execution "
                    "before considering a retry."
                ),
            )

        # Only a normally completed recovery path releases its lease. Exceptions
        # and task cancellation leave it fenced until natural expiry.
        released = await self._persistence.release_run_lease(
            organization_id=organization_id,
            run_id=run_id,
            worker_id=self._worker_id,
            lease_token=lease.lease_token,
        )
        if released is not True:
            return RecoveryWorkerResult(
                outcome="lease_release_unconfirmed",
                plan=result.plan,
                detail=(
                    "Recovery work completed, but the database did not confirm "
                    "lease release. Do not retry this operation until its recorded "
                    "execution outcome has been inspected."
                ),
                harness_snapshot=result.harness_snapshot,
            )
        return result
