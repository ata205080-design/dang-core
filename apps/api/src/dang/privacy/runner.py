from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass
from typing import Protocol

logger = logging.getLogger(__name__)


class DeletionExecutor(Protocol):
    async def process_one(self): ...


@dataclass(frozen=True)
class WorkerRunStats:
    claimed_jobs: int
    idle_polls: int
    failed_jobs: int


async def _wait_or_stop(stop_event: asyncio.Event, delay: float) -> bool:
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=delay)
    except TimeoutError:
        return False
    return True


async def run_account_deletion_worker(
    executor: DeletionExecutor,
    *,
    stop_event: asyncio.Event,
    idle_poll_seconds: float = 5.0,
    error_backoff_seconds: float = 10.0,
) -> WorkerRunStats:
    """Run one deletion executor until shutdown; never enables execution itself.

    The caller must explicitly construct an enabled executor and provide a
    process-lifetime stop event. Idle polling and transient failures are bounded
    by fixed delays; cancellation is deliberately allowed to propagate.
    """
    for name, value in (
        ("idle_poll_seconds", idle_poll_seconds),
        ("error_backoff_seconds", error_backoff_seconds),
    ):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{name} must be a finite positive number")
        if not math.isfinite(value) or value <= 0 or value > 300:
            raise ValueError(f"{name} must be between 0 and 300 seconds")

    claimed_jobs = idle_polls = failed_jobs = 0
    while not stop_event.is_set():
        try:
            result = await executor.process_one()
        except asyncio.CancelledError:
            raise
        except Exception:
            failed_jobs += 1
            logger.exception("Account deletion worker iteration failed")
            if await _wait_or_stop(stop_event, error_backoff_seconds):
                break
            continue

        if result is None:
            idle_polls += 1
            if await _wait_or_stop(stop_event, idle_poll_seconds):
                break
        else:
            claimed_jobs += 1

    return WorkerRunStats(
        claimed_jobs=claimed_jobs,
        idle_polls=idle_polls,
        failed_jobs=failed_jobs,
    )
