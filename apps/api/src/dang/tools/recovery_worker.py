from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Protocol
from uuid import UUID

from dang.tools.recovery import RecoveryAction, RecoveryPlan, RunRecoveryCoordinator
from dang.tools.supabase_execution_persistence import (
    RunLease,
    RunLeaseOutcome,
    SupabaseExecutionPersistence,
)


class RecoveryActionHandler(Protocol):
    async def handle(
        self, *, plan: RecoveryPlan, lease: RunLease
    ) -> str: ...


@dataclass(frozen=True)
class RecoveryWorkerResult:
    outcome: str
    plan: RecoveryPlan | None = None
    detail: str = ""


class RecoveryWorker:
    """Claims one run, plans recovery, and delegates only explicitly supported actions."""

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
    ) -> None:
        if not 1 <= len(worker_id.strip()) <= 128:
            raise ValueError("Worker ID must contain between 1 and 128 characters")
        if not 15 <= lease_seconds <= 300:
            raise ValueError("Run lease duration must be between 15 and 300 seconds")
        self._persistence = persistence
        self._coordinator = coordinator
        self._handler = handler
        self._worker_id = worker_id.strip()
        self._lease_seconds = lease_seconds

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
        if lease.lease_token is None:
            raise ValueError("Acquired run lease did not include a fencing token")

        try:
            plan = await self._coordinator.inspect(
                organization_id=organization_id,
                run_id=run_id,
            )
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
            return RecoveryWorkerResult(
                outcome="handled",
                plan=plan,
                detail=detail,
            )
        finally:
            await self._persistence.release_run_lease(
                organization_id=organization_id,
                run_id=run_id,
                worker_id=self._worker_id,
                lease_token=lease.lease_token,
            )
