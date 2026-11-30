"""Internal recovery run-batch endpoint."""

from __future__ import annotations

from dataclasses import asdict
from hmac import compare_digest

from fastapi import APIRouter, Header, HTTPException

from dang.tools.recovery_batch import RecoveryBatchRunner


def build_runs_router(
    *,
    recovery_batch_runner: RecoveryBatchRunner | None,
    recovery_webhook_key: str | None,
) -> APIRouter:
    """Build the existing authenticated recovery worker endpoint."""
    router = APIRouter()

        @router.post(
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
    

    return router
