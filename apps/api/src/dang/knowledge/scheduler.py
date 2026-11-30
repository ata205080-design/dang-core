from __future__ import annotations

import logging
import os
from datetime import UTC, datetime, timedelta
from typing import Protocol

from apscheduler.schedulers.asyncio import AsyncIOScheduler

logger = logging.getLogger(__name__)


class KnowledgeWorker(Protocol):
    async def run_batch(self, *, limit: int = 10): ...


def _bounded_int_setting(name: str, *, default: int, minimum: int, maximum: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc
    if not minimum <= value <= maximum:
        raise RuntimeError(f"{name} must be between {minimum} and {maximum}")
    return value


def build_knowledge_scheduler(
    *,
    worker: KnowledgeWorker | None,
    enabled: bool,
) -> AsyncIOScheduler | None:
    """Build an opt-in queue poller; Supabase remains the durable job source."""
    if not enabled:
        return None
    if worker is None:
        raise RuntimeError(
            "DANG_KNOWLEDGE_WORKER_ENABLED requires a configured knowledge worker"
        )

    interval_seconds = _bounded_int_setting(
        "DANG_KNOWLEDGE_WORKER_INTERVAL_SECONDS",
        default=5,
        minimum=1,
        maximum=300,
    )
    batch_size = _bounded_int_setting(
        "DANG_KNOWLEDGE_WORKER_BATCH_SIZE",
        default=10,
        minimum=1,
        maximum=50,
    )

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
