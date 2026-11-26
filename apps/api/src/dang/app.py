from __future__ import annotations

import os
from dataclasses import asdict
from hmac import compare_digest
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.knowledge.api import router as knowledge_router
from dang.knowledge.runtime import KnowledgeRuntime
from dang.knowledge.runtime_factory import build_knowledge_runtime
from dang.tools.adapters.n8n_observer import N8nExecutionObserver
from dang.tools.approval_api import router as approval_router
from dang.tools.recovery_batch import RecoveryBatchRunner
from dang.tools.recovery_runtime import build_recovery_batch_runner
from dang.tools.recovery_verifiers import ToolEffectVerifierRegistry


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

    application = FastAPI(
        title="DANG Core API",
        version="0.1.0",
        docs_url="/docs",
        redoc_url=None,
    )
    application.state.supabase_rest = supabase_client
    application.state.recovery_batch_runner = recovery_batch_runner
    application.state.knowledge_runtime = knowledge_runtime
    application.include_router(approval_router)
    application.include_router(knowledge_router)

    @application.post("/internal/recovery/run-batch", tags=["internal"], include_in_schema=False)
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
