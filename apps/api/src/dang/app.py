from __future__ import annotations

import os
from dataclasses import asdict
from hmac import compare_digest
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException

from dang.api.v1.customer_chat import router as customer_chat_router
from dang.api.v1.staff_messaging import router as staff_messaging_router
from dang.api.v1.voice import router as staff_voice_router
from dang.audio.runtime import StaffVoiceRuntime, configured_staff_voice
from dang.customer_responder.service import CustomerResponder

from dang.api.v1.agent import router as agent_router
from dang.api.v1.live_voice import router as live_voice_router
from dang.audio.live_gateway import LiveGateway, configured_live_gateway
from dang.api.v1.free_chat import router as free_chat_router
from dang.api.v1.mobile_session import router as mobile_session_router
from dang.api.v1.model_catalog import router as model_catalog_router
from dang.providers.gemini_catalog import GeminiCatalog, configured_gemini_catalog
from dang.providers.gemini_free_chat import GeminiFreeChat, configured_gemini_free_chat
from dang.api.v1.operations import router as operations_router
from dang.api.v1.router import router as v1_router
from dang.audit.logger import AuditEventWriter
from dang.billing.service import BillingService
from dang.conversations.runtime_factory import build_conversation_memory_service
from dang.conversations.service import ConversationMemoryService
from dang.conversations.store import SupabaseConversationStore
from dang.api.v1.contracts import AgentRunBody, OperationAcceptBody, OperationResolveBody
from dang.core.agent import AgentCore
from dang.core.dependencies import RuntimeDependencies
from dang.lifespan import build_lifespan
from dang.core.runtime_factory import build_agent_core_runtime
from dang.integrations.mobile_identity_link import FirebaseUidVerifier, configured_mobile_link
from dang.integrations.supabase_identity import SupabaseIdentityProvider
from dang.integrations.supabase_rest import SupabaseRestClient
from dang.knowledge.runtime import KnowledgeRuntime
from dang.knowledge.runtime_factory import build_knowledge_runtime
from dang.knowledge.scheduler import build_knowledge_scheduler
from dang.tools.recovery import ExecutionObserver
from dang.tools.recovery_batch import RecoveryBatchRunner
from dang.tools.recovery_runtime import build_recovery_batch_runner
from dang.tools.recovery_verifiers import ToolEffectVerifierRegistry
from dang.tools.operation_scheduler import build_operation_scheduler
from dang.workflows.runtime import (
    build_workflow_engine,
    build_workflow_node_executor,
    build_workflow_trigger_service,
)
from dang.workflows.scheduler import build_workflow_scheduler

__all__ = ["AgentRunBody", "OperationAcceptBody", "OperationResolveBody", "create_app"]

def _configured_recovery_runner(
    supabase_client: SupabaseRestClient,
    *,
    execution_observer: ExecutionObserver,
) -> tuple[RecoveryBatchRunner, str]:
    webhook_key = os.getenv("DANG_RECOVERY_WEBHOOK_KEY", "")
    if not webhook_key:
        raise RuntimeError("DANG_RECOVERY_ENABLED requires DANG_RECOVERY_WEBHOOK_KEY")

    try:
        batch_limit = int(os.getenv("DANG_RECOVERY_BATCH_LIMIT", "25"))
        max_concurrency = int(os.getenv("DANG_RECOVERY_MAX_CONCURRENCY", "4"))
    except ValueError as exc:
        raise RuntimeError("Recovery batch settings must be integers") from exc

    runner = build_recovery_batch_runner(
        supabase_client=supabase_client,
        execution_observer=execution_observer,
        effect_verifier=ToolEffectVerifierRegistry(),
        worker_id=os.getenv("DANG_RECOVERY_WORKER_ID", f"recovery-{uuid4()}"),
        max_concurrency=max_concurrency,
        batch_limit=batch_limit,
    )
    return runner, webhook_key


def create_app(
    supabase_client: SupabaseRestClient | None = None,
    *,
    recovery_batch_runner: RecoveryBatchRunner | None = None,
    recovery_webhook_key: str | None = None,
    recovery_execution_observer: ExecutionObserver | None = None,
    knowledge_runtime: KnowledgeRuntime | None = None,
    agent_core: AgentCore | None = None,
    identity_provider: SupabaseIdentityProvider | None = None,
    conversation_store: SupabaseConversationStore | None = None,
    conversation_memory_service: ConversationMemoryService | None = None,
    customer_responder: CustomerResponder | None = None,
    staff_voice: StaffVoiceRuntime | None = None,
    gemini_catalog: GeminiCatalog | None = None,
    gemini_free_chat: GeminiFreeChat | None = None,
    live_gateway: LiveGateway | None = None,
    mobile_link_verifier: FirebaseUidVerifier | None = None,
) -> FastAPI:
    """Create the DANG API application with explicit optional runtime wiring."""
    if supabase_client is None:
        project_url = os.getenv("SUPABASE_URL", "")
        secret_key = os.getenv("SUPABASE_SECRET_KEY", "")
        if not project_url or not secret_key:
            raise RuntimeError("SUPABASE_URL and SUPABASE_SECRET_KEY must be configured")
        supabase_client = SupabaseRestClient(project_url=project_url, secret_key=secret_key)

    if recovery_webhook_key is None:
        recovery_webhook_key = os.getenv("DANG_RECOVERY_WEBHOOK_KEY")

    recovery_enabled = os.getenv("DANG_RECOVERY_ENABLED", "").lower() == "true"
    if recovery_batch_runner is None and recovery_enabled:
        if recovery_execution_observer is None:
            raise RuntimeError(
                "DANG_RECOVERY_ENABLED requires an injected execution observer"
            )
        recovery_batch_runner, configured_key = _configured_recovery_runner(
            supabase_client,
            execution_observer=recovery_execution_observer,
        )
        recovery_webhook_key = recovery_webhook_key or configured_key

    workflow_engine_enabled_raw = os.getenv(
        "DANG_WORKFLOW_ENGINE_ENABLED", "false"
    ).strip().lower()
    if workflow_engine_enabled_raw not in {"true", "false"}:
        raise RuntimeError("DANG_WORKFLOW_ENGINE_ENABLED must be true or false")
    workflow_engine = (
        build_workflow_engine(supabase_client)
        if workflow_engine_enabled_raw == "true"
        else None
    )
    knowledge_enabled = os.getenv("DANG_KNOWLEDGE_ENABLED", "").lower() == "true"
    if knowledge_runtime is None and knowledge_enabled:
        knowledge_runtime = build_knowledge_runtime(supabase_client=supabase_client)

    agent_core_enabled = os.getenv("DANG_AGENT_CORE_ENABLED", "").lower() == "true"
    if agent_core is None and agent_core_enabled:
        if knowledge_runtime is None:
            raise RuntimeError(
                "DANG_AGENT_CORE_ENABLED requires DANG_KNOWLEDGE_ENABLED and a configured knowledge runtime"
            )
        agent_core = build_agent_core_runtime(
            supabase_client=supabase_client,
            knowledge_runtime=knowledge_runtime,
        )

    conversation_enabled = (
        os.getenv("DANG_CONVERSATION_MEMORY_ENABLED", "").lower() == "true"
    )
    if conversation_enabled:
        if not agent_core_enabled and agent_core is None:
            raise RuntimeError(
                "DANG_CONVERSATION_MEMORY_ENABLED requires the Agent Core runtime"
            )
        if conversation_store is None:
            conversation_store = SupabaseConversationStore(supabase_client)
        if conversation_memory_service is None:
            conversation_memory_service = build_conversation_memory_service(
                store=conversation_store,
            )

    if identity_provider is None:
        identity_provider = SupabaseIdentityProvider(supabase_client)

    workflow_scheduler_enabled_raw = os.getenv(
        "DANG_WORKFLOW_SCHEDULER_ENABLED", "false"
    ).strip().lower()
    if workflow_scheduler_enabled_raw not in {"true", "false"}:
        raise RuntimeError("DANG_WORKFLOW_SCHEDULER_ENABLED must be true or false")
    workflow_scheduler = build_workflow_scheduler(
        engine=workflow_engine,
        enabled=workflow_scheduler_enabled_raw == "true",
    )

    workflow_trigger_service = (
        build_workflow_trigger_service(workflow_engine)
        if workflow_engine is not None
        else None
    )

    workflow_node_executor = (
        build_workflow_node_executor(agent_core, identity_provider)
        if workflow_engine is not None and agent_core is not None
        else None
    )

    operation_worker = getattr(agent_core, "_operation_worker", None)
    operation_ledger = getattr(agent_core, "_operation_ledger", None)
    operation_worker_key = (
        os.getenv("DANG_OPERATION_WORKER_WEBHOOK_KEY", "")
        if operation_worker is not None
        else ""
    )

    scheduler_enabled_raw = os.getenv(
        "DANG_OPERATION_SCHEDULER_ENABLED", "false"
    ).strip().lower()
    if scheduler_enabled_raw not in {"true", "false"}:
        raise RuntimeError("DANG_OPERATION_SCHEDULER_ENABLED must be true or false")
    operation_scheduler = build_operation_scheduler(
        worker=operation_worker,
        enabled=scheduler_enabled_raw == "true",
    )

    knowledge_worker = getattr(knowledge_runtime, "worker", None)
    knowledge_worker_enabled_raw = os.getenv(
        "DANG_KNOWLEDGE_WORKER_ENABLED", "false"
    ).strip().lower()
    if knowledge_worker_enabled_raw not in {"true", "false"}:
        raise RuntimeError("DANG_KNOWLEDGE_WORKER_ENABLED must be true or false")
    knowledge_scheduler = build_knowledge_scheduler(
        worker=knowledge_worker,
        enabled=knowledge_worker_enabled_raw == "true",
    )

    owns_staff_voice = staff_voice is None
    if owns_staff_voice:
        staff_voice = configured_staff_voice()

    if gemini_catalog is None:
        gemini_catalog = configured_gemini_catalog()

    if gemini_free_chat is None:
        gemini_free_chat = configured_gemini_free_chat()

    if live_gateway is None:
        live_gateway = configured_live_gateway()

    application = FastAPI(
        title="DANG Core API",
        version="0.1.0",
        docs_url="/docs",
        redoc_url=None,
        lifespan=build_lifespan(
            operation_scheduler=operation_scheduler,
            knowledge_scheduler=knowledge_scheduler,
            workflow_scheduler=workflow_scheduler,
            close_staff_voice=staff_voice.close if owns_staff_voice and staff_voice is not None else None,
        ),
    )
    billing_service = BillingService(supabase_client)
    audit_writer = AuditEventWriter(supabase_client)
    runtime = RuntimeDependencies(
        supabase_rest=supabase_client,
        audit_writer=audit_writer,
        identity_provider=identity_provider,
        billing_service=billing_service,
        recovery_batch_runner=recovery_batch_runner,
        knowledge_runtime=knowledge_runtime,
        knowledge_scheduler=knowledge_scheduler,
        agent_core=agent_core,
        operation_worker=operation_worker,
        operation_ledger=operation_ledger,
        operation_scheduler=operation_scheduler,
        operation_worker_webhook_key=operation_worker_key,
        conversation_store=conversation_store,
        conversation_memory_service=conversation_memory_service,
        workflow_engine=workflow_engine,
        workflow_node_executor=workflow_node_executor,
        workflow_trigger_service=workflow_trigger_service,
        workflow_scheduler=workflow_scheduler,
        customer_responder=customer_responder,
        staff_voice=staff_voice,
        gemini_catalog=gemini_catalog,
        gemini_free_chat=gemini_free_chat,
        live_gateway=live_gateway,
    )
    application.state.runtime = runtime

    # Preserve the established state attributes for existing domain routers and
    # integrations while new routers resolve the same instances via get_runtime.
    application.state.supabase_rest = runtime.supabase_rest
    application.state.audit_writer = runtime.audit_writer
    application.state.identity_provider = runtime.identity_provider
    application.state.billing_service = runtime.billing_service
    application.state.recovery_batch_runner = runtime.recovery_batch_runner
    application.state.knowledge_runtime = runtime.knowledge_runtime
    application.state.knowledge_scheduler = runtime.knowledge_scheduler
    application.state.agent_core = runtime.agent_core
    application.state.operation_worker = runtime.operation_worker
    application.state.operation_ledger = runtime.operation_ledger
    application.state.operation_scheduler = runtime.operation_scheduler
    application.state.conversation_store = runtime.conversation_store
    application.state.conversation_memory_service = runtime.conversation_memory_service
    application.state.workflow_engine = runtime.workflow_engine
    application.state.workflow_scheduler = runtime.workflow_scheduler
    application.state.workflow_node_executor = runtime.workflow_node_executor
    application.state.workflow_trigger_service = runtime.workflow_trigger_service
    application.include_router(v1_router)
    application.include_router(agent_router)
    mobile_sessions = os.getenv("DANG_MOBILE_SESSION_ENABLED", "false").strip().lower()
    if mobile_sessions not in {"true", "false"}:
        raise RuntimeError("DANG_MOBILE_SESSION_ENABLED must be true or false")
    if mobile_sessions == "true":
        application.state.mobile_link_verifier = mobile_link_verifier or configured_mobile_link()
        application.include_router(mobile_session_router)
    if live_gateway is not None:
        application.include_router(live_voice_router)
    if gemini_catalog is not None:
        application.include_router(model_catalog_router)
    if gemini_free_chat is not None:
        application.include_router(free_chat_router)
    application.include_router(operations_router)
    staff_messaging = os.getenv("DANG_STAFF_MESSAGING_ENABLED", "false").strip().lower()
    if staff_messaging not in {"true", "false"}:
        raise RuntimeError("DANG_STAFF_MESSAGING_ENABLED must be true or false")
    if staff_messaging == "true":
        application.include_router(staff_messaging_router)
    if customer_responder is not None:
        application.include_router(customer_chat_router)
    if staff_voice is not None:
        application.include_router(staff_voice_router)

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
