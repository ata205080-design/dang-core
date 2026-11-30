from __future__ import annotations

import asyncio
import logging

from dang.core.config import get_settings
from dang.integrations.supabase_rest import SupabaseRestClient
from dang.knowledge.runtime_factory import build_knowledge_runtime



async def run_worker() -> None:
    settings = get_settings()
    project_url = settings.supabase_url.strip()
    secret_key = settings.supabase_secret_key.get_secret_value().strip()
    if not project_url or not secret_key:
        raise RuntimeError("SUPABASE_URL and SUPABASE_SECRET_KEY must be configured")
    client = SupabaseRestClient(project_url=project_url, secret_key=secret_key)
    runtime = build_knowledge_runtime(supabase_client=client, settings=settings)
    if runtime.worker is None:
        raise RuntimeError("Knowledge worker runtime is not configured")
    batch_size = settings.dang_knowledge_worker_standalone_batch_size
    poll_seconds = settings.dang_knowledge_worker_poll_seconds
    logging.basicConfig(level=settings.log_level)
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
