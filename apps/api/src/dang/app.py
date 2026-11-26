from __future__ import annotations

import os

from fastapi import FastAPI

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.approval_api import router as approval_router


def create_app(
    supabase_client: SupabaseRestClient | None = None,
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
    application.include_router(approval_router)

    @application.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "dang-core-api"}

    return application
