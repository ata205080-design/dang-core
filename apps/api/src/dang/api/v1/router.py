"""Central API router assembly for DANG.

Static endpoint modules are mounted once. Runtime-dependent endpoint factories
are composed here so the application has one authoritative routing graph.
Individual endpoint modules retain their paths, authentication and contracts.
"""

from __future__ import annotations

from fastapi import APIRouter

from dang.api.v1.actions import build_actions_router
from dang.api.v1.agents import build_agent_router
from dang.api.v1.health import router as health_router
from dang.api.v1.runs import build_runs_router
from dang.audio.api import router as audio_router
from dang.billing.api import router as billing_router
from dang.billing.apple_storekit_api import router as apple_storekit_router
from dang.conversations.service import ConversationMemoryService
from dang.conversations.store import SupabaseConversationStore
from dang.core.agent import AgentCore
from dang.integrations.supabase_identity import SupabaseIdentityProvider
from dang.knowledge.api import router as knowledge_router
from dang.models.api import router as models_router
from dang.privacy.api import router as privacy_router
from dang.tools.approval_api import router as approvals_router
from dang.tools.operation_ledger import SupabaseOperationLedger
from dang.tools.operation_worker import OperationOutboxWorker
from dang.tools.recovery_batch import RecoveryBatchRunner

# Static routes are available for tooling that inspects the module-level router.
# The application factory uses build_api_v1_router() to include runtime-bound
# routes in the same graph.
router = APIRouter()
router.include_router(health_router)
router.include_router(audio_router)
router.include_router(knowledge_router)
router.include_router(billing_router)
router.include_router(apple_storekit_router)
router.include_router(models_router)
router.include_router(privacy_router)
router.include_router(approvals_router)


def build_api_v1_router(
    *,
    agent_core: AgentCore | None,
    identity_provider: SupabaseIdentityProvider,
    conversation_store: SupabaseConversationStore | None,
    conversation_memory_service: ConversationMemoryService | None,
    operation_ledger: SupabaseOperationLedger | None,
    operation_worker: OperationOutboxWorker | None,
    operation_worker_key: str,
    recovery_batch_runner: RecoveryBatchRunner | None,
    recovery_webhook_key: str | None,
) -> APIRouter:
    """Assemble all public and internal API routes around injected services.

    The returned router is a fresh instance. No global router is mutated, which
    prevents duplicate route registration when tests or deployments build more
    than one FastAPI application in the same process.
    """
    api_router = APIRouter()
    api_router.include_router(router)
    api_router.include_router(
        build_agent_router(
            agent_core=agent_core,
            identity_provider=identity_provider,
            conversation_store=conversation_store,
            conversation_memory_service=conversation_memory_service,
        )
    )
    api_router.include_router(
        build_actions_router(
            agent_core=agent_core,
            identity_provider=identity_provider,
            operation_ledger=operation_ledger,
            operation_worker=operation_worker,
            operation_worker_key=operation_worker_key,
        )
    )
    api_router.include_router(
        build_runs_router(
            recovery_batch_runner=recovery_batch_runner,
            recovery_webhook_key=recovery_webhook_key,
        )
    )
    return api_router


__all__ = ["build_api_v1_router", "router"]
