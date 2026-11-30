from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Protocol

from apscheduler.schedulers.asyncio import AsyncIOScheduler

logger = logging.getLogger(__name__)


class KnowledgeWorker(Protocol):
    async def run_batch(self, *, limit: int = 10): ...


def build_knowledge_scheduler(
    *,
    worker: KnowledgeWorker | None,
    enabled: bool,
    interval_seconds: int = 5,
    batch_size: int = 10,
) -> AsyncIOScheduler | None:
    """Build an opt-in queue poller; Supabase remains the durable job source."""
    if not enabled:
        return None
    if worker is None:
        raise RuntimeError(
            "DANG_KNOWLEDGE_WORKER_ENABLED requires a configured knowledge worker"
        )

    if type(interval_seconds) is not int or not 1 <= interval_seconds <= 300:
        raise ValueError("Knowledge scheduler interval must be between 1 and 300 seconds")
    if type(batch_size) is not int or not 1 <= batch_size <= 50:
        raise ValueError("Knowledge scheduler batch size must be between 1 and 50")

    async def poll_knowledge_queue() -> None:
        try:
            report = await worker.run_batch(limit=batch_size)
        except Exception:  # noqa: BLE001
            logger.exception("Scheduled DANG knowledge ingestion poll failed")
            return
        logger.info(
            "Scheduled DANG knowledge ingestion poll completed",
            extra={
                "claimed": report.claimed,
                "completed": report.completed,
                "failed": report.failed,
                "deferred": report.deferred,
            },
        )

    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(
        poll_knowledge_queue,
        trigger="interval",
        seconds=interval_seconds,
        id="dang-knowledge-ingestion-poll",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=max(5, interval_seconds),
        next_run_time=datetime.now(UTC) + timedelta(seconds=interval_seconds),
    )
    return scheduler
