from __future__ import annotations

import logging
import os
from datetime import UTC, datetime, timedelta
from typing import Protocol

from apscheduler.schedulers.asyncio import AsyncIOScheduler

logger = logging.getLogger(__name__)


class WorkflowWaitReleaser(Protocol):
    async def release_due_waits(self, *, limit: int = 100) -> int: ...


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


def build_workflow_scheduler(
    *,
    engine: WorkflowWaitReleaser | None,
    enabled: bool,
) -> AsyncIOScheduler | None:
    """Build an opt-in poller for durable workflow wait deadlines.

    The database is the source of truth. The poller only releases due wait nodes;
    it does not execute workflow nodes or start any worker itself.
    """
    if not enabled:
        return None
    if engine is None:
        raise RuntimeError(
            "DANG_WORKFLOW_SCHEDULER_ENABLED requires DANG_WORKFLOW_ENGINE_ENABLED"
        )

    interval_seconds = _bounded_int_setting(
        "DANG_WORKFLOW_SCHEDULER_INTERVAL_SECONDS",
        default=5,
        minimum=1,
        maximum=300,
    )
    batch_size = _bounded_int_setting(
        "DANG_WORKFLOW_SCHEDULER_BATCH_SIZE",
        default=50,
        minimum=1,
        maximum=500,
    )

    async def release_due_workflow_waits() -> None:
        try:
            released = await engine.release_due_waits(limit=batch_size)
        except Exception:  # noqa: BLE001
            logger.exception("Scheduled DANG workflow wait release failed")
            return
        logger.info(
            "Scheduled DANG workflow wait release completed",
            extra={"released": released, "batch_size": batch_size},
        )

    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(
        release_due_workflow_waits,
        trigger="interval",
        seconds=interval_seconds,
        id="dang-workflow-due-wait-release",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=max(5, interval_seconds),
        next_run_time=datetime.now(UTC) + timedelta(seconds=interval_seconds),
    )
    return scheduler


__all__ = ["WorkflowWaitReleaser", "build_workflow_scheduler"]
