from __future__ import annotations

from typing import Any

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.adapters.n8n_observer import N8nExecutionObserver
from dang.tools.recovery import RunRecoveryCoordinator
from dang.tools.recovery_actions import BusinessEffectVerifier, SupabaseRecoveryActionHandler
from dang.tools.recovery_batch import RecoveryBatchRunner
from dang.tools.recovery_candidates import SupabaseRecoveryCandidateSource
from dang.tools.recovery_worker import RecoveryWorker
from dang.tools.supabase_execution_persistence import (
    RunLease,
    RunLeaseOutcome,
    SupabaseExecutionPersistence,
)


class WorkerBoundLeasePersistence:
    """Reject acquired leases whose returned owner differs from the requesting worker."""

    def __init__(
        self, persistence: SupabaseExecutionPersistence, *, worker_id: str
    ) -> None:
        self._persistence = persistence
        self._worker_id = worker_id.strip()
        if not self._worker_id:
            raise ValueError("Worker ID is required for lease ownership validation")

    async def claim_run(
        self,
        *,
        organization_id,
        run_id,
        worker_id: str,
        lease_seconds: int = 60,
    ) -> RunLease:
        if worker_id != self._worker_id:
            raise ValueError("Lease claim worker ID does not match the bound worker")
        lease = await self._persistence.claim_run(
            organization_id=organization_id,
            run_id=run_id,
            worker_id=worker_id,
            lease_seconds=lease_seconds,
        )
        if (
            lease.outcome == RunLeaseOutcome.ACQUIRED
            and lease.worker_id != self._worker_id
        ):
            raise ValueError("Acquired lease owner does not match the requesting worker")
        return lease

    def __getattr__(self, name: str) -> Any:
        return getattr(self._persistence, name)


def build_recovery_batch_runner(
    *,
    supabase_client: SupabaseRestClient,
    n8n_observer: N8nExecutionObserver,
    effect_verifier: BusinessEffectVerifier,
    worker_id: str,
    max_concurrency: int = 4,
    batch_limit: int = 25,
) -> RecoveryBatchRunner:
    """Compose one explicitly invoked recovery batch; does not start a scheduler."""
    persistence = SupabaseExecutionPersistence(supabase_client)
    coordinator = RunRecoveryCoordinator(
        persistence=persistence, observer=n8n_observer
    )
    handler = SupabaseRecoveryActionHandler(
        persistence=persistence, observer=n8n_observer, verifier=effect_verifier
    )
    worker_persistence = WorkerBoundLeasePersistence(
        persistence, worker_id=worker_id
    )
    worker = RecoveryWorker(
        persistence=worker_persistence,
        coordinator=coordinator,
        handler=handler,
        worker_id=worker_id,
    )
    source = SupabaseRecoveryCandidateSource(supabase_client)
    return RecoveryBatchRunner(
        source=source,
        worker=worker,
        max_concurrency=max_concurrency,
        batch_limit=batch_limit,
    )
