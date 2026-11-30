from __future__ import annotations

import logging
from dataclasses import asdict
from hmac import compare_digest
from uuid import uuid4

import httpx
from fastapi import FastAPI, Header, HTTPException

from dang.api.v1.actions import build_actions_router
from dang.api.v1.agents import build_agent_router
from dang.api.v1.router import router as api_v1_router
from dang.audio.runtime import AudioRuntime, build_audio_runtime
from dang.billing.service import BillingService
from dang.conversations.runtime_factory import build_conversation_memory_service
from dang.conversations.service import ConversationMemoryService
from dang.conversations.store import SupabaseConversationStore
from dang.core.agent import AgentCore
from dang.core.config import Settings, get_settings
from dang.core.runtime_factory import build_agent_core_runtime
from dang.core.tracing import RequestContextMiddleware
from dang.integrations.supabase_identity import SupabaseIdentityProvider
from dang.integrations.supabase_rest import SupabaseRestClient
from dang.knowledge.runtime import KnowledgeRuntime
from dang.knowledge.runtime_factory import build_knowledge_runtime
from dang.knowledge.scheduler import build_knowledge_scheduler
from dang.lifespan import build_lifespan
from dang.tools.adapters.n8n_observer import N8nExecutionObserver
from dang.tools.egress_policy import require_egress_policy_acknowledgement
from dang.tools.operation_scheduler import build_operation_scheduler
from dang.tools.recovery_batch import RecoveryBatchRunner
from dang.tools.recovery_runtime import build_recovery_batch_runner
from dang.tools.recovery_verifiers import ToolEffectVerifierRegistry

def _configured_recovery_runner(
    supabase_client: SupabaseRestClient,
    settings: Settings,
) -> tuple[RecoveryBatchRunner, str]:
    n8n_base_url = settings.n8n_api_base_url.strip()
    n8n_api_key = settings.n8n_api_key.get_secret_value()
    webhook_key = settings.dang_recovery_webhook_key.get_secret_value()
    if not n8n_base_url or not n8n_api_key or not webhook_key:
        raise RuntimeError(
            "DANG_RECOVERY_ENABLED requires N8N_API_BASE_URL, N8N_API_KEY, "
            "and DANG_RECOVERY_WEBHOOK_KEY"
        )
    egress_proxy_url = require_egress_policy_acknowledgement()

    observer = N8nExecutionObserver(
        base_url=n8n_base_url,
        api_key=n8n_api_key,
        proxy_url=egress_proxy_url,
    )
    runner = build_recovery_batch_runner(
        supabase_client=supabase_client,
        n8n_observer=observer,
        effect_verifier=ToolEffectVerifierRegistry(),
        worker_id=settings.dang_recovery_worker_id or f"recovery-{uuid4()}",
        max_concurrency=settings.dang_recovery_max_concurrency,
        batch_limit=settings.dang_recovery_batch_limit,
    )
    return runner, webhook_key


def create_app(
    supabase_client: SupabaseRestClient | None = None,
    *,
    recovery_batch_runner: RecoveryBatchRunner | None = None,
    recovery_webhook_key: str | None = None,
    knowledge_runtime: KnowledgeRuntime | None = None,
    audio_runtime: AudioRuntime | None = None,
    agent_core: AgentCore | None = None,
    identity_provider: SupabaseIdentityProvider | None = None,
    conversation_store: SupabaseConversationStore | None = None,
    conversation_memory_service: ConversationMemoryService | None = None,
) -> FastAPI:
    """Create the DANG API application with explicit optional runtime wiring."""
    settings = get_settings()
    try:
        settings.validate_runtime_requirements(require_supabase=supabase_client is None)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc

    if supabase_client is None:
        supabase_client = SupabaseRestClient(
            project_url=settings.supabase_url,
            secret_key=settings.supabase_secret_key.get_secret_value(),
        )

    if recovery_webhook_key is None:
        recovery_webhook_key = settings.dang_recovery_webhook_key.get_secret_value() or None

    recovery_enabled = settings.dang_recovery_enabled
    if recovery_batch_runner is None and recovery_enabled:
        recovery_batch_runner, configured_key = _configured_recovery_runner(
            supabase_client, settings
        )
        recovery_webhook_key = recovery_webhook_key or configured_key

    knowledge_enabled = settings.dang_knowledge_enabled
    if knowledge_runtime is None and knowledge_enabled:
        knowledge_runtime = build_knowledge_runtime(supabase_client=supabase_client)

    if audio_runtime is None and settings.dang_audio_enabled:
        audio_runtime = build_audio_runtime()

    agent_core_enabled = settings.dang_agent_core_enabled
    if agent_core is None and agent_core_enabled:
        if knowledge_runtime is None:
            raise RuntimeError(
                "DANG_AGENT_CORE_ENABLED requires DANG_KNOWLEDGE_ENABLED and a configured knowledge runtime"
            )
        agent_core = build_agent_core_runtime(
            supabase_client=supabase_client,
            knowledge_runtime=knowledge_runtime,
        )

    conversation_enabled = settings.dang_conversation_memory_enabled
    if conversation_enabled:
        if not agent_core_enabled and agent_core is None:
            raise RuntimeError(
                "DANG_CONVERSATION_MEMORY_ENABLED requires the Agent Core runtime"
            )
        if conversation_store is None:
            conversation_store = SupabaseConversationStore(supabase_client)
        if conversation_memory_service is None:
            conversation_memory_service = build_conversation_memory_service(
                supabase_client=supabase_client,
            )

    if identity_provider is None:
        identity_provider = SupabaseIdentityProvider(supabase_client)

    operation_worker = getattr(agent_core, "_operation_worker", None)
    operation_ledger = getattr(agent_core, "_operation_ledger", None)
    operation_worker_key = (
        settings.dang_operation_worker_webhook_key.get_secret_value()
        if operation_worker is not None
        else ""
    )

    operation_scheduler = build_operation_scheduler(
        worker=operation_worker,
        enabled=settings.dang_operation_scheduler_enabled,
    )

    knowledge_worker = getattr(knowledge_runtime, "worker", None)
    knowledge_scheduler = build_knowledge_scheduler(
        worker=knowledge_worker,
        enabled=settings.dang_knowledge_worker_enabled,
    )

    lifespan = build_lifespan(
        operation_scheduler=operation_scheduler,
        knowledge_scheduler=knowledge_scheduler,
        audio_runtime=audio_runtime,
    )
    application = FastAPI(
        title="DANG Core API",
        version="0.1.0",
        docs_url="/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    application.add_middleware(RequestContextMiddleware)
    application.state.supabase_rest = supabase_client
    application.state.identity_provider = identity_provider
    application.state.billing_service = BillingService(supabase_client)
    application.state.recovery_batch_runner = recovery_batch_runner
    application.state.knowledge_runtime = knowledge_runtime
    application.state.audio_runtime = audio_runtime
    application.state.knowledge_scheduler = knowledge_scheduler
    application.state.agent_core = agent_core
    application.state.model_router = getattr(
        getattr(agent_core, "_planner", None),
        "_model_router",
        None,
    )
    application.state.operation_worker = operation_worker
    application.state.operation_ledger = operation_ledger
    application.state.operation_scheduler = operation_scheduler
    application.state.conversation_store = conversation_store
    application.state.conversation_memory_service = conversation_memory_service
    application.include_router(api_v1_router)
    application.include_router(
        build_agent_router(
            agent_core=agent_core,
            identity_provider=identity_provider,
            conversation_store=conversation_store,
            conversation_memory_service=conversation_memory_service,
        )
    )
    application.include_router(
        build_actions_router(
            agent_core=agent_core,
            identity_provider=identity_provider,
            operation_ledger=operation_ledger,
            operation_worker=operation_worker,
            operation_worker_key=operation_worker_key,
        )
    )

    @application.post(
        "/internal/recovery/run-batch",
        tags=["internal"],
        include_in_schema=False,
    )
    async def run_recovery_batch(
        x_dang_recovery_key: str | None = Header(default=None),
    ) -> dict:
        if recovery_batch_runner is None or not recovery_webhook_key:
            raise HTTPException(status_code=503, detail="Recovery runner is not configured")
        if not x_dang_recovery_key or not compare_digest(x_dang_recovery_key, recovery_webhook_key):
            raise HTTPException(status_code=401, detail="Unauthorized")
        result = await recovery_batch_runner.run_batch()
        return asdict(result)

    return application
