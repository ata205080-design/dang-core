from __future__ import annotations

import logging
import os
from datetime import UTC, datetime, timedelta
from typing import Protocol

from apscheduler.schedulers.asyncio import AsyncIOScheduler

logger = logging.getLogger(__name__)


class OperationWorker(Protocol):
    async def run_once(self, *, limit: int = 25): ...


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


def build_operation_scheduler(
    *,
    worker: OperationWorker | None,
    enabled: bool,
) -> AsyncIOScheduler | None:
    """Build an opt-in poller; Supabase remains the durable source of queued work."""
    if not enabled:
        return None
    if worker is None:
        raise RuntimeError(
            "DANG_OPERATION_SCHEDULER_ENABLED requires DANG_OPERATION_WORKER_ENABLED"
        )

    interval_seconds = _bounded_int_setting(
        "DANG_OPERATION_SCHEDULER_INTERVAL_SECONDS",
        default=5,
        minimum=1,
        maximum=300,
    )
    batch_size = _bounded_int_setting(
        "DANG_OPERATION_SCHEDULER_BATCH_SIZE",
        default=25,
        minimum=1,
        maximum=100,
    )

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
