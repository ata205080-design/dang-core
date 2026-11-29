import asyncio
import httpx
from dataclasses import replace
from uuid import UUID

import pytest

from dang.knowledge.contracts import KnowledgeWorkerLease
from dang.knowledge.queue import KnowledgeIngestionJob
from dang.knowledge.worker import KnowledgeIngestionWorker

ORG = UUID("11111111-1111-4111-8111-111111111111")
DOC = UUID("22222222-2222-4222-8222-222222222222")
JOB = UUID("33333333-3333-4333-8333-333333333333")
LEASE = UUID("44444444-4444-4444-8444-444444444444")


def _job():
    return KnowledgeIngestionJob(
        job_id=JOB,
        organization_id=ORG,
        document_id=DOC,
        source_uri=f"{ORG}/{DOC}/policy.pdf",
        title="policy.pdf",
        metadata={"filename": "policy.pdf", "content_type": "application/pdf"},
        lease_token=LEASE,
        attempts=1,
    )


class FakeQueue:
    def __init__(self, *, heartbeat_result=True):
        self.heartbeat_result = heartbeat_result
        self.heartbeats = 0
        self.failures = []
        self.jobs = [_job()]

    async def claim(self, **kwargs):
        return self.jobs

    async def heartbeat(self, **kwargs):
        self.heartbeats += 1
        return self.heartbeat_result

    async def fail(self, **kwargs):
        self.failures.append(kwargs)
        return True


class FakeStorageClient:
    def __init__(self, *, delay=0):
        self.delay = delay
        self.cancelled = False
        self.calls = []

    async def download_storage_object(self, **kwargs):
        self.calls.append(kwargs)
        assert kwargs["object_path"] == _job().source_uri
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            return b"safe pdf bytes"
        except asyncio.CancelledError:
            self.cancelled = True
            raise


class FakeIngestion:
    def __init__(self, *, delay=0, error=None):
        self.delay = delay
        self.error = error
        self.calls = []
        self.cancelled = False

    async def ingest(self, **kwargs):
        self.calls.append(kwargs)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            if self.error:
                raise self.error
        except asyncio.CancelledError:
            self.cancelled = True
            raise


def _worker(queue, ingestion, storage=None):
    return KnowledgeIngestionWorker(
        queue=queue,
        client=storage or FakeStorageClient(),
        ingestion=ingestion,
        worker_id="worker-test",
        max_file_bytes=1024,
        lease_seconds=60,
        heartbeat_interval_seconds=0.01,
    )


async def test_worker_processes_claimed_job_with_fenced_lease_and_heartbeat():
    queue = FakeQueue()
    ingestion = FakeIngestion(delay=0.04)
    result = await _worker(queue, ingestion).run_batch(limit=1)

    assert result.claimed == 1
    assert result.completed == 1
    assert result.failed == 0
    assert result.deferred == 0
    assert queue.heartbeats >= 1
    assert queue.failures == []
    assert ingestion.calls[0]["worker_lease"] == KnowledgeWorkerLease(JOB, LEASE)
    assert ingestion.calls[0]["content"] == b"safe pdf bytes"


async def test_worker_rejects_storage_path_not_bound_to_claimed_document():
    queue = FakeQueue()
    queue.jobs = [replace(_job(), source_uri=f"{ORG}/99999999-9999-4999-8999-999999999999/secret.pdf")]
    storage = FakeStorageClient()
    ingestion = FakeIngestion()

    result = await _worker(queue, ingestion, storage).run_batch(limit=1)

    assert result.failed == 1
    assert storage.calls == []
    assert ingestion.calls == []
    assert queue.failures[0]["error_code"] == "value_error"


async def test_worker_rejects_storage_basename_not_matching_document_metadata():
    queue = FakeQueue()
    queue.jobs = [replace(_job(), source_uri=f"{ORG}/{DOC}/different.pdf")]
    storage = FakeStorageClient()
    ingestion = FakeIngestion()

    result = await _worker(queue, ingestion, storage).run_batch(limit=1)

    assert result.failed == 1
    assert storage.calls == []
    assert ingestion.calls == []
    assert queue.failures[0]["error_code"] == "value_error"


async def test_worker_rejects_unsafe_filename_metadata_before_storage_download():
    queue = FakeQueue()
    job = replace(_job(), metadata={"filename": "../secret.pdf", "content_type": "application/pdf"})
    queue.jobs = [job]
    storage = FakeStorageClient()
    ingestion = FakeIngestion()

    result = await _worker(queue, ingestion, storage).run_batch(limit=1)

    assert result.failed == 1
    assert storage.calls == []
    assert ingestion.calls == []
    assert queue.failures[0]["error_code"] == "value_error"


async def test_worker_records_terminal_document_errors_without_retry():
    queue = FakeQueue()
    ingestion = FakeIngestion(error=ValueError("unsupported file"))
    result = await _worker(queue, ingestion).run_batch(limit=1)

    assert result.failed == 1
    assert result.completed == 0
    assert queue.failures == [
        {
            "job_id": JOB,
            "lease_token": LEASE,
            "error_code": "value_error",
            "retryable": False,
        }
    ]


async def test_worker_cancels_processing_when_lease_is_lost():
    queue = FakeQueue(heartbeat_result=False)
    ingestion = FakeIngestion(delay=1)
    result = await _worker(queue, ingestion).run_batch(limit=1)

    assert result.deferred == 1
    assert result.failed == 0
    assert ingestion.cancelled is True
    assert queue.failures == []



async def test_worker_heartbeats_while_storage_download_is_in_progress():
    queue = FakeQueue()
    storage = FakeStorageClient(delay=0.04)
    ingestion = FakeIngestion()
    result = await _worker(queue, ingestion, storage).run_batch(limit=1)

    assert result.completed == 1
    assert queue.heartbeats >= 1
    assert len(ingestion.calls) == 1


async def test_worker_cancels_storage_download_when_lease_is_lost():
    queue = FakeQueue(heartbeat_result=False)
    storage = FakeStorageClient(delay=1)
    ingestion = FakeIngestion()
    result = await _worker(queue, ingestion, storage).run_batch(limit=1)

    assert result.deferred == 1
    assert result.failed == 0
    assert storage.cancelled is True
    assert ingestion.calls == []
    assert queue.failures == []



async def test_worker_serializes_overlapping_batch_requests_before_claiming():
    class TrackingQueue(FakeQueue):
        def __init__(self):
            super().__init__()
            self.active_claims = 0
            self.max_active_claims = 0

        async def claim(self, **kwargs):
            self.active_claims += 1
            self.max_active_claims = max(
                self.max_active_claims, self.active_claims
            )
            try:
                await asyncio.sleep(0.01)
                return self.jobs
            finally:
                self.active_claims -= 1

    class TrackingIngestion(FakeIngestion):
        def __init__(self):
            super().__init__(delay=0.04)
            self.active = 0
            self.max_active = 0

        async def ingest(self, **kwargs):
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            try:
                await super().ingest(**kwargs)
            finally:
                self.active -= 1

    queue = TrackingQueue()
    ingestion = TrackingIngestion()
    worker = _worker(queue, ingestion)

    first, second = await asyncio.gather(
        worker.run_batch(limit=1),
        worker.run_batch(limit=1),
    )

    assert first.completed == second.completed == 1
    assert queue.max_active_claims == 1
    assert ingestion.max_active == 1



def test_worker_rejects_concurrency_above_process_safety_cap():
    with pytest.raises(ValueError, match="between 1 and 4"):
        KnowledgeIngestionWorker(
            queue=FakeQueue(),
            client=FakeStorageClient(),
            ingestion=FakeIngestion(),
            worker_id="worker-test",
            max_file_bytes=1024,
            max_concurrency=5,
        )


async def test_worker_marks_transient_embedding_transport_failure_retryable():
    queue = FakeQueue()
    ingestion = FakeIngestion(error=httpx.ReadTimeout("embedding request timed out"))

    result = await _worker(queue, ingestion).run_batch(limit=1)

    assert result.failed == 1
    assert result.completed == 0
    assert queue.failures == [
        {
            "job_id": JOB,
            "lease_token": LEASE,
            "error_code": "read_timeout",
            "retryable": True,
        }
    ]
