from __future__ import annotations

from uuid import uuid4

import httpx
from fastapi import FastAPI
from redis.asyncio import Redis

from dang.api.v1.router import build_api_v1_router
from dang.audio.runtime import AudioRuntime, build_audio_runtime
from dang.billing.service import BillingService
from dang.chat.api import InMemoryChatQuota, build_chat_router
from dang.chat.auth import (
    EnvironmentMembershipStub,
    FirebaseTokenVerifier,
    SupabaseFirebaseMembershipResolver,
)
from dang.chat.gemini_stream import GeminiSSEClient
from dang.chat.linked_session_middleware import FirebaseLinkedSessionMiddleware
from dang.chat.membership_api import build_firebase_membership_router
from dang.chat.quota import RedisChatQuota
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
from dang.tools.egress_policy import require_egress_policy_acknowledgement
from dang.tools.operation_scheduler import build_operation_scheduler
from dang.tools.recovery import ExecutionObserver
from dang.tools.recovery_batch import RecoveryBatchRunner
from dang.tools.recovery_runtime import build_recovery_batch_runner
from dang.tools.recovery_verifiers import ToolEffectVerifierRegistry


def _configured_recovery_runner(
    supabase_client: SupabaseRestClient,
    settings: Settings,
    observer: ExecutionObserver,
) -> tuple[RecoveryBatchRunner, str]:
    webhook_key = settings.dang_recovery_webhook_key.get_secret_value()
    if not webhook_key:
        raise RuntimeError("DANG_RECOVERY_ENABLED requires DANG_RECOVERY_WEBHOOK_KEY")
    require_egress_policy_acknowledgement(
        enforced=settings.dang_egress_policy_enforced,
        proxy_url=settings.dang_egress_proxy_url,
    )
    runner = build_recovery_batch_runner(
        supabase_client=supabase_client,
        observer=observer,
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
    recovery_observer: ExecutionObserver | None = None,
    knowledge_runtime: KnowledgeRuntime | None = None,
    audio_runtime: AudioRuntime | None = None,
    agent_core: AgentCore | None = None,
    identity_provider: SupabaseIdentityProvider | None = None,
    conversation_store: SupabaseConversationStore | None = None,
    conversation_memory_service: ConversationMemoryService | None = None,
) -> FastAPI:
    """Create the DANG API application with explicit optional runtime wiring."""
    try:
        settings = get_settings()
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
        if recovery_observer is None:
            raise RuntimeError(
                "DANG_RECOVERY_ENABLED requires an injected provider-neutral recovery observer"
            )
        recovery_batch_runner, configured_key = _configured_recovery_runner(
            supabase_client, settings, recovery_observer
        )
        recovery_webhook_key = recovery_webhook_key or configured_key

    knowledge_enabled = settings.dang_knowledge_enabled
    if knowledge_runtime is None and knowledge_enabled:
        knowledge_runtime = build_knowledge_runtime(
            supabase_client=supabase_client,
            settings=settings,
        )

    if audio_runtime is None and settings.dang_audio_enabled:
        audio_runtime = build_audio_runtime(settings)

    agent_core_enabled = settings.dang_agent_core_enabled
    if agent_core is None and agent_core_enabled:
        if knowledge_runtime is None:
            raise RuntimeError(
                "DANG_AGENT_CORE_ENABLED requires DANG_KNOWLEDGE_ENABLED "
                "and a configured knowledge runtime"
            )
        agent_core = build_agent_core_runtime(
            supabase_client=supabase_client,
            knowledge_runtime=knowledge_runtime,
            settings=settings,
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
        interval_seconds=settings.dang_operation_scheduler_interval_seconds,
        batch_size=settings.dang_operation_scheduler_batch_size,
    )

    knowledge_worker = getattr(knowledge_runtime, "worker", None)
    knowledge_scheduler = build_knowledge_scheduler(
        worker=knowledge_worker,
        enabled=settings.dang_knowledge_worker_enabled,
        interval_seconds=settings.dang_knowledge_worker_interval_seconds,
        batch_size=settings.dang_knowledge_worker_batch_size,
    )

    chat_http_client = None
    chat_redis_client = None
    chat_api_key = (
        settings.dang_llm_gemini_api_key.get_secret_value()
        or settings.gemini_api_key.get_secret_value()
    )
    chat_router = None
    membership_router = None
    firebase_verifier = None
    database_memberships = None
    if settings.dang_firebase_project_id:
        firebase_verifier = FirebaseTokenVerifier(settings.dang_firebase_project_id)
        database_memberships = SupabaseFirebaseMembershipResolver(supabase_client)
        membership_router = build_firebase_membership_router(
            verifier=firebase_verifier,
            memberships=database_memberships,
            supabase_client=supabase_client,
        )
    if settings.dang_firebase_project_id and chat_api_key:
        if settings.dang_chat_allow_environment_memberships:
            if settings.dang_environment not in {"development", "test"}:
                raise RuntimeError(
                    "DANG_CHAT_ALLOW_ENVIRONMENT_MEMBERSHIPS is permitted only when "
                    "DANG_ENVIRONMENT is development or test"
                )
            try:
                memberships = EnvironmentMembershipStub.from_json(
                    settings.dang_chat_memberships_json or "{}"
                )
            except (TypeError, ValueError) as exc:
                raise RuntimeError("DANG_CHAT_MEMBERSHIPS_JSON is invalid") from exc
        else:
            memberships = database_memberships

        quota_redis_url = settings.dang_chat_quota_redis_url.get_secret_value()
        if not quota_redis_url:
            broker_url = settings.dang_celery_broker_url.get_secret_value()
            if broker_url.startswith(("redis://", "rediss://")):
                quota_redis_url = broker_url

        if quota_redis_url:
            chat_redis_client = Redis.from_url(
                quota_redis_url,
                decode_responses=True,
                socket_connect_timeout=2,
                socket_timeout=2,
                health_check_interval=30,
            )
            chat_quota = RedisChatQuota(
                chat_redis_client,
                requests_per_minute=settings.dang_chat_quota_requests_per_minute,
            )
        elif settings.dang_chat_allow_in_memory_quota:
            chat_quota = InMemoryChatQuota(
                requests_per_minute=settings.dang_chat_quota_requests_per_minute
            )
        else:
            raise RuntimeError(
                "DANG_CHAT_QUOTA_REDIS_URL must be configured; "
                "in-memory quota requires DANG_CHAT_ALLOW_IN_MEMORY_QUOTA=true"
            )

        chat_http_client = httpx.AsyncClient(timeout=60.0)
        chat_router = build_chat_router(
            verifier=firebase_verifier,
            memberships=memberships,
            quota=chat_quota,
            gemini=GeminiSSEClient(
                chat_http_client,
                api_key=chat_api_key,
                model=settings.dang_chat_gemini_model,
            ),
        )

    lifespan = build_lifespan(
        managed_http_client=chat_http_client,
        managed_redis_client=chat_redis_client,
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
    if firebase_verifier is not None:
        application.add_middleware(
            FirebaseLinkedSessionMiddleware,
            verifier=firebase_verifier,
            identity_provider=identity_provider,
            supabase_client=supabase_client,
            require_linked_session=settings.dang_firebase_linked_session_required,
        )
    application.add_middleware(RequestContextMiddleware)
    application.state.settings = settings
    application.state.supabase_rest = supabase_client
    application.state.chat_membership_resolver = (
        memberships if chat_router is not None else None
    )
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
    application.include_router(
        build_api_v1_router(
            agent_core=agent_core,
            identity_provider=identity_provider,
            conversation_store=conversation_store,
            conversation_memory_service=conversation_memory_service,
            operation_ledger=operation_ledger,
            operation_worker=operation_worker,
            operation_worker_key=operation_worker_key,
            recovery_batch_runner=recovery_batch_runner,
            recovery_webhook_key=recovery_webhook_key,
        )
    )
    if membership_router is not None:
        application.include_router(membership_router)
    if chat_router is not None:
        application.include_router(chat_router)

    return application
