from __future__ import annotations

import logging
import os
from dataclasses import asdict
from hmac import compare_digest
from uuid import UUID, uuid4

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from dang.billing.api import router as billing_router
from dang.billing.service import BillingService
from dang.conversations.runtime_factory import build_conversation_memory_service
from dang.conversations.service import ConversationMemoryService
from dang.conversations.store import (
    ConversationAccessError,
    ConversationIdempotencyConflict,
    SupabaseConversationStore,
)
from dang.core.agent import AgentCore
from dang.core.runtime_factory import build_agent_core_runtime
from dang.integrations.supabase_identity import (
    AuthenticatedOrganizationUser,
    IdentityAuthenticationError,
    IdentityAuthorizationError,
    IdentityProviderUnavailableError,
    SupabaseIdentityProvider,
)
from dang.integrations.supabase_rest import SupabaseRestClient
from dang.knowledge.api import router as knowledge_router
from dang.knowledge.runtime import KnowledgeRuntime
from dang.knowledge.runtime_factory import build_knowledge_runtime
from dang.privacy.api import router as privacy_router
from dang.tools.adapters.n8n_observer import N8nExecutionObserver
from dang.tools.approval_api import router as approval_router
from dang.tools.contracts import TrustedExecutionContext
from dang.tools.recovery_batch import RecoveryBatchRunner
from dang.tools.recovery_runtime import build_recovery_batch_runner
from dang.tools.recovery_verifiers import ToolEffectVerifierRegistry

logger = logging.getLogger(__name__)
agent_bearer = HTTPBearer(auto_error=False)


class AgentRunBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    organization_id: UUID
    message: str = Field(min_length=1, max_length=8000)
    language: str = Field(default="auto", min_length=2, max_length=63)
    conversation_id: UUID | None = None
    request_id: UUID | None = None


class ApprovalContinueBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID


def _configured_recovery_runner(
    supabase_client: SupabaseRestClient,
) -> tuple[RecoveryBatchRunner, str]:
    n8n_base_url = os.getenv("N8N_API_BASE_URL", "").strip()
    n8n_api_key = os.getenv("N8N_API_KEY", "")
    webhook_key = os.getenv("DANG_RECOVERY_WEBHOOK_KEY", "")
    if not n8n_base_url or not n8n_api_key or not webhook_key:
        raise RuntimeError(
            "DANG_RECOVERY_ENABLED requires N8N_API_BASE_URL, N8N_API_KEY, "
            "and DANG_RECOVERY_WEBHOOK_KEY"
        )

    try:
        batch_limit = int(os.getenv("DANG_RECOVERY_BATCH_LIMIT", "25"))
        max_concurrency = int(os.getenv("DANG_RECOVERY_MAX_CONCURRENCY", "4"))
    except ValueError as exc:
        raise RuntimeError("Recovery batch settings must be integers") from exc

    observer = N8nExecutionObserver(base_url=n8n_base_url, api_key=n8n_api_key)
    runner = build_recovery_batch_runner(
        supabase_client=supabase_client,
        n8n_observer=observer,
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
    knowledge_runtime: KnowledgeRuntime | None = None,
    knowledge_worker_webhook_key: str | None = None,
    agent_core: AgentCore | None = None,
    identity_provider: SupabaseIdentityProvider | None = None,
    conversation_store: SupabaseConversationStore | None = None,
    conversation_memory_service: ConversationMemoryService | None = None,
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
    if knowledge_worker_webhook_key is None:
        knowledge_worker_webhook_key = os.getenv("DANG_KNOWLEDGE_WORKER_WEBHOOK_KEY")
    if knowledge_worker_webhook_key and len(knowledge_worker_webhook_key) < 32:
        raise RuntimeError("DANG_KNOWLEDGE_WORKER_WEBHOOK_KEY must contain at least 32 characters")

    recovery_enabled = os.getenv("DANG_RECOVERY_ENABLED", "").lower() == "true"
    if recovery_batch_runner is None and recovery_enabled:
        recovery_batch_runner, configured_key = _configured_recovery_runner(supabase_client)
        recovery_webhook_key = recovery_webhook_key or configured_key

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
                supabase_client=supabase_client,
            )

    if identity_provider is None:
        identity_provider = SupabaseIdentityProvider(supabase_client)

    application = FastAPI(
        title="DANG Core API",
        version="0.1.0",
        docs_url="/docs",
        redoc_url=None,
    )
    application.state.supabase_rest = supabase_client
    application.state.identity_provider = identity_provider
    application.state.billing_service = BillingService(supabase_client)
    application.state.recovery_batch_runner = recovery_batch_runner
    application.state.knowledge_runtime = knowledge_runtime
    application.state.agent_core = agent_core
    application.state.conversation_store = conversation_store
    application.state.conversation_memory_service = conversation_memory_service
    application.include_router(approval_router)
    application.include_router(billing_router)
    application.include_router(privacy_router)
    application.include_router(knowledge_router)

    @application.post("/v1/agent/run", tags=["agent"])
    async def run_agent(
        body: AgentRunBody,
        credentials: HTTPAuthorizationCredentials | None = Depends(agent_bearer),  # noqa: B008
    ) -> dict:
        if agent_core is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Agent Core is not configured",
            )
        if body.conversation_id is not None and conversation_store is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Conversation memory is not configured",
            )
        if credentials is None or not credentials.credentials:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Bearer access token is required",
            )
        try:
            identity: AuthenticatedOrganizationUser = await identity_provider.authenticate(
                access_token=credentials.credentials,
                organization_id=body.organization_id,
            )
        except IdentityAuthenticationError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired access token",
            ) from exc
        except IdentityAuthorizationError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Active organization membership is required",
            ) from exc
        except IdentityProviderUnavailableError as exc:
            logger.exception("Supabase identity verification failed")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Identity verification service is unavailable",
            ) from exc

        if identity.organization_id != body.organization_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Authenticated organization does not match the requested organization",
            )

        request_id = body.request_id or uuid4()
        conversation_id = body.conversation_id
        conversation_context = ""
        access_token = credentials.credentials

        if conversation_store is not None:
            try:
                if conversation_id is None:
                    conversation_id = await conversation_store.create_conversation(
                        organization_id=identity.organization_id,
                        request_id=request_id,
                        title=body.message[:160],
                        access_token=access_token,
                    )
                else:
                    await conversation_store.load_context(
                        conversation_id=conversation_id,
                        organization_id=identity.organization_id,
                        access_token=access_token,
                    )

                await conversation_store.append_message(
                    conversation_id=conversation_id,
                    organization_id=identity.organization_id,
                    request_id=request_id,
                    role="user",
                    content=body.message,
                    access_token=access_token,
                )
                if conversation_memory_service is not None:
                    loaded_context = await conversation_memory_service.load(
                        conversation_id=conversation_id,
                        organization_id=identity.organization_id,
                        access_token=access_token,
                    )
                else:
                    loaded_context = await conversation_store.load_context(
                        conversation_id=conversation_id,
                        organization_id=identity.organization_id,
                        access_token=access_token,
                    )
                conversation_context = loaded_context.render()
            except ConversationIdempotencyConflict as exc:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Request ID was reused with different conversation data",
                ) from exc
            except ConversationAccessError as exc:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Conversation is unavailable",
                ) from exc
            except httpx.HTTPError as exc:
                logger.exception("Conversation persistence failed")
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Conversation service is unavailable",
                ) from exc
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Conversation request is invalid",
                ) from exc

        context = TrustedExecutionContext(
            request_id=request_id,
            trace_id=uuid4(),
            organization_id=identity.organization_id,
            user_id=identity.user_id,
            role=identity.role,
            permissions=set(),
        )
        try:
            result = await agent_core.handle(
                user_request=body.message,
                context=context,
                language=body.language,
                data_classification="internal",
                conversation_context=conversation_context,
                access_token=access_token,
            )
        except httpx.HTTPError as exc:
            logger.exception("Agent Core dependency failed")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Agent dependency is unavailable",
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Agent request could not be processed",
            ) from exc
        except Exception as exc:
            logger.exception("Agent Core request failed")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Agent request failed",
            ) from exc

        if conversation_store is not None and conversation_id is not None and result.response:
            try:
                await conversation_store.append_message(
                    conversation_id=conversation_id,
                    organization_id=identity.organization_id,
                    request_id=request_id,
                    role="assistant",
                    content=result.response,
                    access_token=access_token,
                )
                if conversation_memory_service is not None:
                    updated_context = await conversation_memory_service.load(
                        conversation_id=conversation_id,
                        organization_id=identity.organization_id,
                        access_token=access_token,
                    )
                    try:
                        await conversation_memory_service.refresh_summary(
                            context=updated_context,
                            language=body.language,
                            data_classification="internal",
                            access_token=access_token,
                        )
                    except Exception:
                        logger.warning("Conversation summary refresh failed", exc_info=True)
            except httpx.HTTPError:
                logger.exception("Assistant response could not be persisted")

        return {
            "status": result.status,
            "plan_id": str(result.plan.plan_id),
            "conversation_id": str(conversation_id) if conversation_id else None,
            "request_id": str(request_id),
            "response": result.response,
            "error_code": result.error_code,
            "approval_required": result.guardrails.status == "approval_required",
            "approval_id": str(getattr(result, "approval_id", None)) if getattr(result, "approval_id", None) else None,
            "knowledge_sources": [
                {
                    "document_id": str(source.document_id),
                    "chunk_id": str(source.chunk_id),
                    "score": source.score,
                }
                for source in getattr(result, "knowledge_sources", ())
            ],
        }

    @application.post(
        "/v1/approvals/{approval_id}/continue",
        tags=["approvals"],
    )
    async def continue_approved_execution(
        approval_id: UUID,
        body: ApprovalContinueBody,
        credentials: HTTPAuthorizationCredentials | None = Depends(agent_bearer),  # noqa: B008
    ) -> dict:
        if agent_core is None:
            raise HTTPException(status_code=503, detail="Agent Core is not configured")
        if credentials is None or not credentials.credentials:
            raise HTTPException(status_code=401, detail="Bearer access token is required")
        try:
            identity: AuthenticatedOrganizationUser = await identity_provider.authenticate(
                access_token=credentials.credentials,
                organization_id=body.organization_id,
            )
        except IdentityAuthenticationError as exc:
            raise HTTPException(status_code=401, detail="Invalid or expired access token") from exc
        except IdentityAuthorizationError as exc:
            raise HTTPException(
                status_code=403,
                detail="Active organization membership is required",
            ) from exc
        except IdentityProviderUnavailableError as exc:
            logger.exception("Supabase identity verification failed during approval continuation")
            raise HTTPException(
                status_code=502,
                detail="Identity verification service is unavailable",
            ) from exc

        if identity.organization_id != body.organization_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Authenticated organization does not match the requested organization",
            )

        context = TrustedExecutionContext(
            request_id=uuid4(),
            trace_id=uuid4(),
            organization_id=identity.organization_id,
            user_id=identity.user_id,
            role=identity.role,
            permissions=set(),
        )
        try:
            result = await agent_core.resume_approved(
                approval_id=approval_id,
                context=context,
            )
        except httpx.HTTPError as exc:
            logger.exception("Approved execution persistence failed")
            raise HTTPException(status_code=502, detail="Approval service is unavailable") from exc
        except Exception as exc:
            logger.exception("Approved execution continuation failed")
            raise HTTPException(status_code=502, detail="Approval continuation failed") from exc

        if result.status.value == "rejected":
            raise HTTPException(
                status_code=409,
                detail=result.error_code or "Approved execution cannot be continued",
            )
        return {
            "status": result.status.value,
            "request_id": str(result.request_id),
            "workflow_execution_id": result.workflow_execution_id,
            "error_code": result.error_code,
            "message": result.message,
        }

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

    @application.post(
        "/internal/knowledge/run-batch",
        tags=["internal"],
        include_in_schema=False,
    )
    async def run_knowledge_ingestion_batch(
        x_dang_knowledge_worker_key: str | None = Header(default=None),
        limit: int = Query(default=10, ge=1, le=50),
    ) -> dict:
        if (
            knowledge_runtime is None
            or knowledge_runtime.worker is None
            or not knowledge_worker_webhook_key
        ):
            raise HTTPException(status_code=503, detail="Knowledge worker is not configured")
        if (
            not x_dang_knowledge_worker_key
            or not compare_digest(x_dang_knowledge_worker_key, knowledge_worker_webhook_key)
        ):
            raise HTTPException(status_code=401, detail="Unauthorized")
        try:
            result = await knowledge_runtime.worker.run_batch(limit=limit)
        except httpx.HTTPError as exc:
            logger.exception("Knowledge ingestion worker dependency failed")
            raise HTTPException(status_code=502, detail="Knowledge worker dependency failed") from exc
        except Exception as exc:
            logger.exception("Knowledge ingestion worker batch failed")
            raise HTTPException(status_code=502, detail="Knowledge worker batch failed") from exc
        return asdict(result)

    @application.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "dang-core-api"}

    return application
