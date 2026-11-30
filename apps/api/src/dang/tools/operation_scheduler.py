from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Protocol

from apscheduler.schedulers.asyncio import AsyncIOScheduler

logger = logging.getLogger(__name__)


class OperationWorker(Protocol):
    async def run_once(self, *, limit: int = 25): ...


def build_operation_scheduler(
    *,
    worker: OperationWorker | None,
    enabled: bool,
    interval_seconds: int = 5,
    batch_size: int = 25,
) -> AsyncIOScheduler | None:
    """Build an opt-in poller; Supabase remains the durable source of queued work."""
    if not enabled:
        return None
    if worker is None:
        raise RuntimeError(
            "DANG_OPERATION_SCHEDULER_ENABLED requires DANG_OPERATION_WORKER_ENABLED"
        )

    if type(interval_seconds) is not int or not 1 <= interval_seconds <= 300:
        raise ValueError("Operation scheduler interval must be between 1 and 300 seconds")
    if type(batch_size) is not int or not 1 <= batch_size <= 100:
        raise ValueError("Operation scheduler batch size must be between 1 and 100")

    async def poll_operation_outbox() -> None:
        try:
            report = await worker.run_once(limit=batch_size)
        except Exception:  # noqa: BLE001
            logger.exception("Scheduled DANG operation outbox poll failed")
            return
        logger.info(
            "Scheduled DANG operation outbox poll completed",
            extra={
                "claimed": report.claimed,
                "succeeded": report.succeeded,
                "retry_scheduled": report.retry_scheduled,
                "dead_lettered": report.dead_lettered,
                "quarantined": report.quarantined,
                "ignored": report.ignored,
                "expired_operations_reconciled": report.expired_operations_reconciled,
            },
        )

    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(
        poll_operation_outbox,
        trigger="interval",
        seconds=interval_seconds,
        id="dang-operation-outbox-poll",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=max(5, interval_seconds),
        next_run_time=datetime.now(UTC) + timedelta(seconds=interval_seconds),
    )
    return scheduler
