from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI

logger = logging.getLogger(__name__)


def build_lifespan(
    *,
    operation_scheduler: Any | None = None,
    knowledge_scheduler: Any | None = None,
    workflow_scheduler: Any | None = None,
    close_staff_voice: Callable[[], Awaitable[None]] | None = None,
) -> Callable[[FastAPI], Any]:
    """Build the API lifespan while keeping scheduler ownership explicit."""

    @asynccontextmanager
    async def lifespan(_application: FastAPI) -> AsyncIterator[None]:
        started_operation = False
        started_knowledge = False
        started_workflow = False
        try:
            if operation_scheduler is not None:
                operation_scheduler.start()
                started_operation = True
                logger.info("DANG operation outbox scheduler started")
            if knowledge_scheduler is not None:
                knowledge_scheduler.start()
                started_knowledge = True
                logger.info("DANG knowledge ingestion scheduler started")
            if workflow_scheduler is not None:
                workflow_scheduler.start()
                started_workflow = True
                logger.info("DANG workflow wait scheduler started")
            yield
        finally:
            # Stop in reverse startup order; a failure must not skip other schedulers.
            try:
                if started_workflow and workflow_scheduler.running:
                    workflow_scheduler.shutdown(wait=False)
                    logger.info("DANG workflow wait scheduler stopped")
            finally:
                try:
                    if started_knowledge and knowledge_scheduler.running:
                        knowledge_scheduler.shutdown(wait=False)
                        logger.info("DANG knowledge ingestion scheduler stopped")
                finally:
                    try:
                        if started_operation and operation_scheduler.running:
                            operation_scheduler.shutdown(wait=False)
                            logger.info("DANG operation outbox scheduler stopped")
                    finally:
                        if close_staff_voice is not None:
                            await close_staff_voice()

    return lifespan
