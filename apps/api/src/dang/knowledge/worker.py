from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass

import httpx

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.knowledge.contracts import KnowledgeWorkerLease
from dang.knowledge.ingestion import KnowledgeIngestionPipeline
from dang.knowledge.queue import KnowledgeIngestionJob, SupabaseKnowledgeIngestionQueue
from dang.knowledge.supabase_repository import KNOWLEDGE_BUCKET

logger = logging.getLogger(__name__)


class KnowledgeWorkerLeaseLost(RuntimeError):
    """Raised when a worker no longer owns the ingestion job lease."""


@dataclass(frozen=True)
class KnowledgeWorkerBatchResult:
    claimed: int
    completed: int
    failed: int
    deferred: int


class KnowledgeIngestionWorker:
    def __init__(
        self,
        *,
        queue: SupabaseKnowledgeIngestionQueue,
        client: SupabaseRestClient,
        ingestion: KnowledgeIngestionPipeline,
        worker_id: str,
        max_file_bytes: int,
        lease_seconds: int = 600,
        heartbeat_interval_seconds: float = 120,
        max_concurrency: int = 4,
    ) -> None:
        if not worker_id.strip() or len(worker_id) > 128:
            raise ValueError("Worker ID must contain between 1 and 128 characters")
        if not 1 <= max_file_bytes <= 100 * 1024 * 1024:
            raise ValueError("Worker file limit must be between 1 byte and 100 MiB")
        if not 30 <= lease_seconds <= 1800:
            raise ValueError("Worker lease must be between 30 and 1800 seconds")
        if not 0 < heartbeat_interval_seconds < lease_seconds:
            raise ValueError("Heartbeat interval must be shorter than the worker lease")
        self._queue = queue
        self._client = client
        self._ingestion = ingestion
        self._worker_id = worker_id
        self._max_file_bytes = max_file_bytes
        self._lease_seconds = lease_seconds
        self._heartbeat_interval_seconds = heartbeat_interval_seconds
        if not 1 <= max_concurrency <= 4:
            raise ValueError("Worker concurrency must be between 1 and 4")
        self._max_concurrency = max_concurrency
        self._batch_lock = asyncio.Lock()

    async def run_batch(self, *, limit: int = 10) -> KnowledgeWorkerBatchResult:
        if not 1 <= limit <= 50:
            raise ValueError("Worker batch size must be between 1 and 50")
        # Serialize batch claims within this worker instance. Concurrent webhook
        # requests must not each claim a full batch and multiply local OCR/RAM use.
        async with self._batch_lock:
            jobs = await self._queue.claim(
                worker_id=self._worker_id,
                limit=min(limit, self._max_concurrency),
                lease_seconds=self._lease_seconds,
            )
            outcomes = await asyncio.gather(
                *(self._process_claimed_job(job) for job in jobs)
            )
            return KnowledgeWorkerBatchResult(
                claimed=len(jobs),
                completed=outcomes.count("completed"),
                failed=outcomes.count("failed"),
                deferred=outcomes.count("deferred"),
            )

    async def _process_claimed_job(self, job: KnowledgeIngestionJob) -> str:
        try:
            await self._process_job(job)
            return "completed"
        except asyncio.CancelledError:
            raise
        except KnowledgeWorkerLeaseLost:
            return "deferred"
        except Exception as exc:  # noqa: BLE001 - persist and isolate every job failure
            try:
                recorded = await self._queue.fail(
                    job_id=job.job_id,
                    lease_token=job.lease_token,
                    error_code=self._error_code(exc),
                    retryable=self._is_retryable(exc),
                )
            except Exception:
                logger.exception("Failed to persist knowledge ingestion failure")
                return "deferred"
            return "failed" if recorded else "deferred"

    async def _process_job(self, job: KnowledgeIngestionJob) -> None:
        filename = job.metadata.get("filename")
        content_type = job.metadata.get("content_type")
        if not isinstance(filename, str) or not filename.strip():
            raise ValueError("Knowledge job filename metadata is invalid")
        if content_type is not None and not isinstance(content_type, str):
            raise ValueError("Knowledge job content type metadata is invalid")
        self._validate_source_uri(job, filename)
        lease = KnowledgeWorkerLease(job.job_id, job.lease_token)
        heartbeat_task = asyncio.create_task(self._heartbeat(job))
        download_task = asyncio.create_task(
            self._client.download_storage_object(
                bucket=KNOWLEDGE_BUCKET,
                object_path=job.source_uri,
                max_bytes=self._max_file_bytes,
            )
        )
        ingestion_task: asyncio.Task | None = None
        try:
            done, _ = await asyncio.wait(
                {download_task, heartbeat_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if heartbeat_task in done:
                await heartbeat_task
                raise KnowledgeWorkerLeaseLost("Knowledge worker lease was lost")
            content = download_task.result()
            ingestion_task = asyncio.create_task(
                self._ingestion.ingest(
                    organization_id=job.organization_id,
                    document_id=job.document_id,
                    filename=filename,
                    content=content,
                    content_type=content_type,
                    worker_lease=lease,
                )
            )
            done, _ = await asyncio.wait(
                {ingestion_task, heartbeat_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if heartbeat_task in done:
                await heartbeat_task
                raise KnowledgeWorkerLeaseLost("Knowledge worker lease was lost")
            ingestion_task.result()
        finally:
            tasks = [download_task, heartbeat_task]
            if ingestion_task is not None:
                tasks.append(ingestion_task)
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    @staticmethod
    def _validate_source_uri(job: KnowledgeIngestionJob, filename: str) -> None:
        parts = job.source_uri.split("/")
        if (
            not filename
            or filename in {".", ".."}
            or "/" in filename
            or "\\" in filename
            or "\x00" in filename
            or len(parts) != 3
            or parts[0] != str(job.organization_id)
            or parts[1] != str(job.document_id)
            or parts[2] != filename
        ):
            raise ValueError("Knowledge storage object path does not match the claimed job")

    async def _heartbeat(self, job: KnowledgeIngestionJob) -> None:
        while True:
            await asyncio.sleep(self._heartbeat_interval_seconds)
            active = await self._queue.heartbeat(
                job_id=job.job_id,
                lease_token=job.lease_token,
                lease_seconds=self._lease_seconds,
            )
            if not active:
                raise KnowledgeWorkerLeaseLost("Knowledge worker lease was lost")

    @staticmethod
    def _is_retryable(error: Exception) -> bool:
        if isinstance(error, (httpx.TransportError, TimeoutError)):
            return True
        if isinstance(error, httpx.HTTPStatusError):
            return error.response.status_code == 429 or error.response.status_code >= 500
        return False

    @staticmethod
    def _error_code(error: Exception) -> str:
        name = re.sub(r"(?<!^)(?=[A-Z])", "_", type(error).__name__).lower()
        return name if re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name) else "ingestion_error"
