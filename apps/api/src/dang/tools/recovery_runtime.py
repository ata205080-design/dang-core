from __future__ import annotations

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.adapters.n8n_observer import N8nExecutionObserver
from dang.tools.recovery import RunRecoveryCoordinator
from dang.tools.recovery_actions import BusinessEffectVerifier, SupabaseRecoveryActionHandler
from dang.tools.recovery_batch import RecoveryBatchRunner
from dang.tools.recovery_candidates import SupabaseRecoveryCandidateSource
from dang.tools.recovery_worker import RecoveryWorker
from dang.tools.supabase_execution_persistence import SupabaseExecutionPersistence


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
    worker = RecoveryWorker(
        persistence=persistence, coordinator=coordinator, handler=handler, worker_id=worker_id
    )
    source = SupabaseRecoveryCandidateSource(supabase_client)
    return RecoveryBatchRunner(
        source=source,
        worker=worker,
        max_concurrency=max_concurrency,
        batch_limit=batch_limit,
    )
