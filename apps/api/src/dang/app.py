from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from dataclasses import asdict
from hmac import compare_digest
from typing import Literal
from uuid import UUID, uuid4

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, status
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from dang.audio.api import router as audio_router
from dang.audio.runtime import AudioRuntime, build_audio_runtime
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
from dang.models.api import router as models_router
from dang.knowledge.runtime import KnowledgeRuntime
from dang.knowledge.runtime_factory import build_knowledge_runtime
from dang.knowledge.scheduler import build_knowledge_scheduler
from dang.privacy.api import router as privacy_router
from dang.tools.adapters.n8n_observer import N8nExecutionObserver
from dang.tools.approval_api import router as approval_router
from dang.tools.contracts import ToolExecutionRequest, TrustedExecutionContext
from dang.tools.recovery_batch import RecoveryBatchRunner
from dang.tools.recovery_runtime import build_recovery_batch_runner
from dang.tools.recovery_verifiers import ToolEffectVerifierRegistry
from dang.tools.operation_scheduler import build_operation_scheduler
from dang.tools.egress_policy import require_egress_policy_acknowledgement

logger = logging.getLogger(__name__)
agent_bearer = HTTPBearer(auto_error=False)


class AgentRunBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    organization_id: UUID
    message: str = Field(min_length=1, max_length=8000)
    language: str = Field(default="en", min_length=2, max_length=20)
    conversation_id: UUID | None = None
    request_id: UUID | None = None


class OperationAcceptBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    request_id: UUID | None = None
    request: ToolExecutionRequest


class OperationResolveBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    organization_id: UUID
    resolution: Literal["succeeded", "final_failure", "cancelled"]
    reason: str = Field(min_length=1, max_length=1000)
    result: dict | None = None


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
    egress_proxy_url = require_egress_policy_acknowledgement()

    try:
        batch_limit = int(os.getenv("DANG_RECOVERY_BATCH_LIMIT", "25"))
        max_concurrency = int(os.getenv("DANG_RECOVERY_MAX_CONCURRENCY", "4"))
    except ValueError as exc:
        raise RuntimeError("Recovery batch settings must be integers") from exc

    observer = N8nExecutionObserver(
        base_url=n8n_base_url,
        api_key=n8n_api_key,
        proxy_url=egress_proxy_url,
    )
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
    audio_runtime: AudioRuntime | None = None,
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

    recovery_enabled = os.getenv("DANG_RECOVERY_ENABLED", "").lower() == "true"
    if recovery_batch_runner is None and recovery_enabled:
        recovery_batch_runner, configured_key = _configured_recovery_runner(supabase_client)
        recovery_webhook_key = recovery_webhook_key or configured_key

    knowledge_enabled = os.getenv("DANG_KNOWLEDGE_ENABLED", "").lower() == "true"
    if knowledge_runtime is None and knowledge_enabled:
        knowledge_runtime = build_knowledge_runtime(supabase_client=supabase_client)

    audio_enabled_raw = os.getenv("DANG_AUDIO_ENABLED", "false").strip().lower()
    if audio_enabled_raw not in {"true", "false"}:
        raise RuntimeError("DANG_AUDIO_ENABLED must be true or false")
    if audio_runtime is None and audio_enabled_raw == "true":
        audio_runtime = build_audio_runtime()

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

    @asynccontextmanager
    async def lifespan(_application: FastAPI):
        if operation_scheduler is not None:
            operation_scheduler.start()
            logger.info("DANG operation outbox scheduler started")
        if knowledge_scheduler is not None:
            knowledge_scheduler.start()
            logger.info("DANG knowledge ingestion scheduler started")
        try:
            yield
        finally:
            if knowledge_scheduler is not None and knowledge_scheduler.running:
                knowledge_scheduler.shutdown(wait=False)
                logger.info("DANG knowledge ingestion scheduler stopped")
            if operation_scheduler is not None and operation_scheduler.running:
                operation_scheduler.shutdown(wait=False)
                logger.info("DANG operation outbox scheduler stopped")
            if audio_runtime is not None:
                await audio_runtime.close()

    application = FastAPI(
        title="DANG Core API",
        version="0.1.0",
        docs_url="/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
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
    application.include_router(approval_router)
    application.include_router(audio_router)
    application.include_router(billing_router)
    application.include_router(privacy_router)
    application.include_router(knowledge_router)
    application.include_router(models_router)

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

        harness_snapshot = getattr(result, "harness_snapshot", None)
        harness_payload = None
        if harness_snapshot is not None:
            harness_payload = {
                "run_id": str(harness_snapshot.run_id),
                "state": harness_snapshot.state.value,
                "version": harness_snapshot.version,
                "checkpoint_version": harness_snapshot.checkpoint_version,
                "current_step_id": harness_snapshot.current_step_id,
                "counters": harness_snapshot.counters.model_dump(),
            }

        return {
            "status": result.status,
            "harness": harness_payload,
            "plan_id": str(result.plan.plan_id),
            "conversation_id": str(conversation_id) if conversation_id else None,
            "request_id": str(request_id),
            "response": result.response,
            "error_code": result.error_code,
            "operations": [
                {
                    "step_id": step_id,
                    "operation_id": (
                        str(tool_result.operation_id)
                        if tool_result.operation_id is not None
                        else None
                    ),
                    "status": tool_result.status.value,
                }
                for step_id, tool_result in result.step_results
            ],
            "approval_required": result.guardrails.status == "approval_required",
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

    @application.post("/v1/operations/accept", tags=["operations"])
    async def accept_operation(
        body: OperationAcceptBody,
        credentials: HTTPAuthorizationCredentials | None = Depends(agent_bearer),  # noqa: B008
    ):
        if agent_core is None or operation_ledger is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Durable operation acceptance is not configured",
            )
        if credentials is None or not credentials.credentials:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Bearer access token is required",
            )
        try:
            identity = await identity_provider.authenticate(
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
            logger.exception("Operation acceptance identity verification failed")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Identity verification service is unavailable",
            ) from exc

        context = TrustedExecutionContext(
            request_id=body.request_id or uuid4(),
            trace_id=uuid4(),
            organization_id=identity.organization_id,
            user_id=identity.user_id,
            role=identity.role,
            permissions=set(),
        )
        try:
            result = await agent_core.accept_operation(
                request=body.request,
                context=context,
            )
        except httpx.HTTPError as exc:
            logger.exception("Durable operation acceptance failed")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Operation acceptance service is unavailable",
            ) from exc
        except (TypeError, ValueError, RuntimeError) as exc:
            logger.exception("Durable operation acceptance failed")
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Operation request could not be accepted",
            ) from exc

        if result.error_code:
            error_status = {
                "TOOL_NOT_FOUND": status.HTTP_404_NOT_FOUND,
                "POLICY_DENIED": status.HTTP_403_FORBIDDEN,
                "OPERATION_IDEMPOTENCY_CONFLICT": status.HTTP_409_CONFLICT,
                "INVALID_TOOL_ARGUMENTS": status.HTTP_422_UNPROCESSABLE_ENTITY,
                "TOOL_VERSION_MISMATCH": status.HTTP_422_UNPROCESSABLE_ENTITY,
            }.get(result.error_code)
            if error_status is not None:
                raise HTTPException(
                    status_code=error_status,
                    detail={
                        "code": result.error_code,
                        "operation_id": (
                            str(result.operation_id) if result.operation_id else None
                        ),
                    },
                )
        if result.status.value == "rejected":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": result.error_code or "OPERATION_REJECTED"},
            )
        if result.status.value == "failed":
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail={"code": result.error_code or "OPERATION_ACCEPTANCE_FAILED"},
            )
        response_status = (
            status.HTTP_202_ACCEPTED
            if result.status.value in {"accepted", "awaiting_approval"}
            else status.HTTP_200_OK
        )
        return JSONResponse(
            status_code=response_status,
            content=result.model_dump(mode="json"),
        )

    @application.get(
        "/v1/operations/{operation_id}",
        tags=["operations"],
    )
    async def get_operation_status(
        operation_id: UUID,
        organization_id: UUID,
        credentials: HTTPAuthorizationCredentials | None = Depends(agent_bearer),  # noqa: B008
    ) -> dict:
        if operation_ledger is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Operation status is not configured",
            )
        if credentials is None or not credentials.credentials:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Bearer access token is required",
            )
        try:
            await identity_provider.authenticate(
                access_token=credentials.credentials,
                organization_id=organization_id,
            )
            operation = await operation_ledger.get_status(
                organization_id=organization_id,
                operation_id=operation_id,
                access_token=credentials.credentials,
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
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Identity verification service is unavailable",
            ) from exc
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in {401, 403}:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Operation is unavailable",
                ) from exc
            logger.exception("Operation status lookup failed")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Operation status service is unavailable",
            ) from exc
        except (httpx.HTTPError, TypeError, ValueError) as exc:
            logger.exception("Operation status lookup failed")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Operation status service is unavailable",
            ) from exc
        if operation is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Operation not found")
        return operation

    @application.post(
        "/v1/operations/{operation_id}/resolve",
        tags=["operations"],
    )
    async def resolve_unknown_operation(
        operation_id: UUID,
        body: OperationResolveBody,
        credentials: HTTPAuthorizationCredentials | None = Depends(agent_bearer),  # noqa: B008
    ) -> dict:
        if operation_ledger is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Operation resolution is not configured",
            )
        if credentials is None or not credentials.credentials:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Bearer access token is required",
            )
        try:
            identity = await identity_provider.authenticate(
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
            logger.exception("Operation resolution identity verification failed")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Identity verification service is unavailable",
            ) from exc

        if identity.role not in {"owner", "admin", "manager"}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="An active organization manager is required",
            )
        try:
            resolved = await operation_ledger.resolve_unknown_operation(
                organization_id=identity.organization_id,
                operation_id=operation_id,
                resolver_user_id=identity.user_id,
                resolution=body.resolution,
                reason=body.reason,
                result=body.result,
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in {400, 422}:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Operation resolution request is invalid",
                ) from exc
            if exc.response.status_code in {401, 403}:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Operation resolution is not authorized",
                ) from exc
            if exc.response.status_code == 409:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Operation is not awaiting unknown-outcome resolution",
                ) from exc
            logger.exception("Unknown operation resolution failed")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Operation resolution service is unavailable",
            ) from exc
        except httpx.HTTPError as exc:
            logger.exception("Unknown operation resolution failed")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Operation resolution service is unavailable",
            ) from exc
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Operation resolution request is invalid",
            ) from exc
        if not resolved:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Operation is not awaiting unknown-outcome resolution",
            )
        return {
            "operation_id": str(operation_id),
            "status": body.resolution,
            "resolved": True,
        }

    @application.post(
        "/internal/operations/run-batch",
        tags=["internal"],
        include_in_schema=False,
    )
    async def run_operation_batch(
        x_dang_operation_worker_key: str | None = Header(
            default=None,
            alias="X-DANG-Operation-Worker-Key",
        ),
        limit: int = 25,
    ) -> dict:
        if operation_worker is None or len(operation_worker_key) < 32:
            raise HTTPException(status_code=503, detail="Operation worker is not configured")
        if (
            not x_dang_operation_worker_key
            or not compare_digest(x_dang_operation_worker_key, operation_worker_key)
        ):
            raise HTTPException(status_code=401, detail="Unauthorized")
        try:
            report = await operation_worker.run_once(limit=limit)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid operation batch limit") from exc
        return asdict(report)

    @application.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "dang-core-api"}

    return application
