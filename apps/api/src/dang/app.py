from __future__ import annotations

import os
from dataclasses import asdict
from hmac import compare_digest

from fastapi import FastAPI, Header, HTTPException

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.approval_api import router as approval_router
from dang.tools.recovery_batch import RecoveryBatchRunner


def create_app(
    supabase_client: SupabaseRestClient | None = None,
    *,
    recovery_batch_runner: RecoveryBatchRunner | None = None,
    recovery_webhook_key: str | None = None,
) -> FastAPI:
    """Create the DANG API application with an injected or environment client."""
    if supabase_client is None:
        project_url = os.getenv("SUPABASE_URL", "")
        secret_key = os.getenv("SUPABASE_SECRET_KEY", "")
        if not project_url or not secret_key:
            raise RuntimeError("SUPABASE_URL and SUPABASE_SECRET_KEY must be configured")
        supabase_client = SupabaseRestClient(
            project_url=project_url,
            secret_key=secret_key,
        )

    application = FastAPI(
        title="DANG Core API",
        version="0.1.0",
        docs_url="/docs",
        redoc_url=None,
    )
    application.state.supabase_rest = supabase_client
    application.state.recovery_batch_runner = recovery_batch_runner
    application.include_router(approval_router)

    @application.post("/internal/recovery/run-batch", tags=["internal"], include_in_schema=False)
    async def run_recovery_batch(
        x_dang_recovery_key: str | None = Header(default=None),
    ) -> dict:
        if recovery_batch_runner is None or not recovery_webhook_key:
            raise HTTPException(status_code=503, detail="Recovery runner is not configured")
        if not x_dang_recovery_key or not compare_digest(
            x_dang_recovery_key, recovery_webhook_key
        ):
            raise HTTPException(status_code=401, detail="Unauthorized")
        result = await recovery_batch_runner.run_batch()
        return asdict(result)

    @application.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "dang-core-api"}

    return application
