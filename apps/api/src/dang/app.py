from __future__ import annotations

import logging
import os
from dataclasses import asdict
from hmac import compare_digest
from uuid import UUID, uuid4

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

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
    language: str = Field(default="en", min_length=2, max_length=20)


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
    agent_core: AgentCore | None = None,
    identity_provider: SupabaseIdentityProvider | None = None,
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

    if identity_provider is None:
        identity_provider = SupabaseIdentityProvider(supabase_client)

    application = FastAPI(
        title="DANG Core API",
        version="0.1.0",
        docs_url="/docs",
        redoc_url=None,
    )
    application.state.supabase_rest = supabase_client
    application.state.recovery_batch_runner = recovery_batch_runner
    application.state.knowledge_runtime = knowledge_runtime
    application.state.agent_core = agent_core
    application.include_router(approval_router)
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

        context = TrustedExecutionContext(
            request_id=uuid4(),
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
                access_token=credentials.credentials,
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

        return {
            "status": result.status,
            "plan_id": str(result.plan.plan_id),
            "response": result.response,
            "error_code": result.error_code,
            "approval_required": result.guardrails.status == "approval_required",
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

    @application.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "dang-core-api"}

    return application
