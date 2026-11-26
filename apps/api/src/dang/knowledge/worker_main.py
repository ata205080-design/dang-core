from __future__ import annotations

import asyncio
import logging
import os

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.knowledge.runtime_factory import build_knowledge_runtime


def _integer_setting(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.getenv(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc
    if not minimum <= value <= maximum:
        raise RuntimeError(f"{name} must be between {minimum} and {maximum}")
    return value


async def run_worker() -> None:
    project_url = os.getenv("SUPABASE_URL", "").strip()
    secret_key = os.getenv("SUPABASE_SECRET_KEY", "").strip()
    if not project_url or not secret_key:
        raise RuntimeError("SUPABASE_URL and SUPABASE_SECRET_KEY must be configured")
    client = SupabaseRestClient(project_url=project_url, secret_key=secret_key)
    runtime = build_knowledge_runtime(supabase_client=client)
    if runtime.worker is None:
        raise RuntimeError("Knowledge worker runtime is not configured")
    batch_size = _integer_setting("DANG_KNOWLEDGE_WORKER_BATCH_SIZE", 4, 1, 10)
    poll_seconds = float(os.getenv("DANG_KNOWLEDGE_WORKER_POLL_SECONDS", "2"))
    if not 0.1 <= poll_seconds <= 60:
        raise RuntimeError("DANG_KNOWLEDGE_WORKER_POLL_SECONDS must be between 0.1 and 60")
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper())
    logger = logging.getLogger(__name__)
    logger.info("Knowledge ingestion worker started")
    while True:
        result = await runtime.worker.run_batch(limit=batch_size)
        if result.claimed == 0:
            await asyncio.sleep(poll_seconds)
        else:
            logger.info(
                "Knowledge ingestion batch completed",
                extra={
                    "claimed": result.claimed,
                    "completed": result.completed,
                    "failed": result.failed,
                    "deferred": result.deferred,
                },
            )


def main() -> None:
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
