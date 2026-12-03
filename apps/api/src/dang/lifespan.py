from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Any

logger = logging.getLogger(__name__)


def build_lifespan(
    *,
    operation_scheduler: Any = None,
    knowledge_scheduler: Any = None,
    audio_runtime: Any = None,
    managed_http_client: Any = None,
    managed_redis_client: Any = None,
) -> Callable[[Any], Any]:
    """Build the FastAPI lifespan while keeping optional runtime ownership explicit.

    The startup/shutdown ordering intentionally matches the existing application
    lifecycle. Optional schedulers are not created or enabled by this module.
    """

    @asynccontextmanager
    async def lifespan(_application: Any):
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
            if managed_http_client is not None:
                await managed_http_client.aclose()
            if managed_redis_client is not None:
                await managed_redis_client.aclose()

    return lifespan
