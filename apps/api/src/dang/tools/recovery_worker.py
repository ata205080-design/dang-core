from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from typing import ClassVar, Protocol
from uuid import UUID

from dang.tools.recovery import RecoveryAction, RecoveryPlan, RunRecoveryCoordinator
from dang.tools.supabase_execution_persistence import (
    RunLease,
    RunLeaseOutcome,
    SupabaseExecutionPersistence,
)


class RecoveryActionHandler(Protocol):
    async def handle(self, *, plan: RecoveryPlan, lease: RunLease) -> str: ...


@dataclass(frozen=True)
class RecoveryWorkerResult:
    outcome: str
    plan: RecoveryPlan | None = None
    detail: str = ""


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

    async def _inspect_and_handle(
        self, *, organization_id: UUID, run_id: UUID, lease: RunLease
    ) -> RecoveryWorkerResult:
        plan = await self._coordinator.inspect(
            organization_id=organization_id,
            run_id=run_id,
        )
        plan = replace(plan, organization_id=organization_id)
        if plan.action not in self._DELEGATABLE_ACTIONS:
            return RecoveryWorkerResult(
                outcome="deferred",
                plan=plan,
                detail=(
                    "This recovery state is observational, approval-gated, "
                    "ambiguous, or unsafe for automatic execution"
                ),
            )

        detail = await self._handler.handle(plan=plan, lease=lease)
        outcome = "deferred" if detail.startswith("deferred:") else "handled"
        return RecoveryWorkerResult(outcome=outcome, plan=plan, detail=detail)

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
            if (
                renewed.run_id != run_id
                or renewed.worker_id != self._worker_id
                or renewed.lease_token != lease.lease_token
            ):
                operation.cancel()
                raise LeaseRenewalUnconfirmed(
                    "Renewal response did not confirm the exact run, worker, and fencing token"
                )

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
        if (
            lease.run_id != run_id
            or lease.worker_id != self._worker_id
            or lease.lease_token is None
        ):
            # Do not release a malformed/mismatched response: it may identify
            # another worker's lease, and release must never target that lease.
            raise ValueError(
                "Acquired run lease did not confirm the requested run, worker, and fencing token"
            )

        try:
            return await self._run_with_heartbeat(
                organization_id=organization_id,
                run_id=run_id,
                lease=lease,
            )
        except LeaseOwnershipLost:
            return RecoveryWorkerResult(
                outcome="lease_lost",
                detail=(
                    "Database rejected lease renewal; recovery stopped. "
                    "Observe the external execution before considering a retry."
                ),
            )
        except LeaseRenewalUnconfirmed:
            return RecoveryWorkerResult(
                outcome="lease_unconfirmed",
                detail=(
                    "Lease renewal could not be confirmed; recovery stopped. "
                    "Observe the external execution before considering a retry."
                ),
            )
        finally:
            await self._persistence.release_run_lease(
                organization_id=organization_id,
                run_id=run_id,
                worker_id=self._worker_id,
                lease_token=lease.lease_token,
            )
