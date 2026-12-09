from __future__ import annotations

import asyncio
import logging
import os
import signal
from collections.abc import Callable
from typing import Any

from dang.app import create_app
from dang.privacy.factory import build_account_deletion_executor
from dang.privacy.runner import run_account_deletion_worker

logger = logging.getLogger(__name__)


def _boolean_setting(name: str, *, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value not in {"true", "false"}:
        raise RuntimeError(f"{name} must be true or false")
    return value == "true"


def _account_deletion_worker_enabled() -> bool:
    worker_enabled = _boolean_setting("DANG_ACCOUNT_DELETION_WORKER_ENABLED")
    execution_enabled = _boolean_setting("DANG_ACCOUNT_DELETION_EXECUTION_ENABLED")
    if execution_enabled and not worker_enabled:
        raise RuntimeError(
            "DANG_ACCOUNT_DELETION_EXECUTION_ENABLED requires "
            "DANG_ACCOUNT_DELETION_WORKER_ENABLED=true"
        )
    if worker_enabled and not execution_enabled:
        raise RuntimeError(
            "Account deletion worker was requested but execution is not explicitly enabled; "
            "set both DANG_ACCOUNT_DELETION_WORKER_ENABLED and "
            "DANG_ACCOUNT_DELETION_EXECUTION_ENABLED to true after approval"
        )
    return worker_enabled and execution_enabled


async def run_worker_service(
    stop_event: asyncio.Event,
    *,
    app_factory: Callable[[], Any] = create_app,
) -> None:
    """Run the existing API-owned operation/knowledge schedulers and optional deletion worker.

    The API lifespan remains the single owner of operation and knowledge scheduler
    startup/shutdown. Account deletion is a separate, destructive capability and
    requires two explicit environment gates; it is never enabled by this entrypoint
    by default.
    """
    deletion_enabled = _account_deletion_worker_enabled()
    application = app_factory()
    deletion_task: asyncio.Task | None = None

    async with application.router.lifespan_context(application):
        try:
            if deletion_enabled:
                runtime = getattr(application.state, "runtime", None)
                supabase_client = getattr(runtime, "supabase_rest", None)
                if supabase_client is None:
                    raise RuntimeError(
                        "Account deletion worker requires the shared runtime Supabase client"
                    )
                executor = build_account_deletion_executor(
                    supabase_client,
                    execution_enabled=True,
                )
                deletion_task = asyncio.create_task(
                    run_account_deletion_worker(executor, stop_event=stop_event),
                    name="dang-account-deletion-worker",
                )
                logger.warning("DANG account deletion worker explicitly enabled")
            else:
                logger.info(
                    "DANG worker service started; account deletion worker remains disabled"
                )

            await stop_event.wait()
        finally:
            stop_event.set()
            if deletion_task is not None:
                # The runner observes the stop event between jobs and during idle
                # waits. Let an in-flight deletion step finish under its own
                # bounded timeout rather than cancelling a destructive operation.
                await asyncio.gather(deletion_task, return_exceptions=True)


async def _run_until_signal() -> None:
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    installed: list[signal.Signals] = []
    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signum, stop_event.set)
            installed.append(signum)
        except (NotImplementedError, RuntimeError):
            # Some event loops (notably Windows) do not expose signal handlers.
            pass
    try:
        await run_worker_service(stop_event)
    finally:
        for signum in installed:
            loop.remove_signal_handler(signum)


def main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper())
    asyncio.run(_run_until_signal())


if __name__ == "__main__":
    main()
