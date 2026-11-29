import hashlib
from uuid import uuid4

from fastapi.testclient import TestClient

from dang.app import create_app
from dang.knowledge.contracts import KnowledgeSearchResult
from dang.knowledge.ingestion import IngestionResult
from dang.knowledge.runtime import KnowledgeRuntime
from dang.knowledge.worker import KnowledgeWorkerBatchResult


class RepositoryFake:
    def __init__(self):
        self.claims = []
        self.failures = []
        self.uploads = []
        self.creates = []
        self.deletes = []
        self.statuses = []

    async def begin_document_ingestion(self, *, document_id, access_token):
        self.claims.append((document_id, access_token))
        return self.organization_id

    async def fail_document_ingestion(self, *, document_id, access_token):
        self.failures.append((document_id, access_token))
        return True

    async def upload_document_file(self, **kwargs):
        self.uploads.append(kwargs)

    async def create_document(self, **kwargs):
        self.creates.append(kwargs)
        return kwargs["document_id"]

    async def delete_document_file(self, **kwargs):
        self.deletes.append(kwargs)

    async def get_ingestion_status(self, **kwargs):
        self.statuses.append(kwargs)
        return {
            "document_id": str(kwargs["document_id"]),
            "document_status": "processing",
            "job_status": "processing",
            "attempts": 2,
            "last_error_code": None,
            "updated_at": "2026-11-26T22:00:00Z",
        }


class QueueFake:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    async def enqueue(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return uuid4()


class IngestionFake:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    async def ingest(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return IngestionResult(
            organization_id=kwargs["organization_id"],
            document_id=kwargs["document_id"],
            chunk_count=3,
            embedding_dimensions=1024,
        )


class SearchFake:
    async def search(self, **kwargs):
        self.kwargs = kwargs
        return KnowledgeSearchResult(hits=(), degraded_sources=())


def build_client(*, error=None, max_upload_bytes=1024, create_error=None, queue_error=None, queue_available=True):
    repository = RepositoryFake()
    repository.organization_id = uuid4()
    if create_error:
        async def fail_create(**kwargs):
            raise create_error
        repository.create_document = fail_create
    ingestion = IngestionFake(error)
    queue = QueueFake(queue_error) if queue_available else None
    runtime = KnowledgeRuntime(
        repository=repository,
        ingestion=ingestion,
        search=SearchFake(),
        queue=queue,
        max_upload_bytes=max_upload_bytes,
    )
    client = TestClient(create_app(
        supabase_client=type("SupabaseFake", (), {})(),
        knowledge_runtime=runtime,
    ))
    return client, repository, ingestion, runtime, queue


def test_upload_creates_private_storage_object_then_document_and_ingests():
    client, repository, ingestion, _, queue = build_client()
    organization_id = repository.organization_id
    response = client.post(
        f"/v1/knowledge/documents?organization_id={organization_id}&filename=handbook.txt",
        content=b"Company handbook",
        headers={"Authorization": "Bearer user-token", "Content-Type": "text/plain"},
    )
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "queued"
    assert body["job_id"]
    assert len(queue.calls) == 1
    assert queue.calls[0]["organization_id"] == organization_id
    assert queue.calls[0]["access_token"] == "user-token"
    assert body["source_uri"].startswith(f"{organization_id}/")
    assert repository.uploads[0]["access_token"] == "user-token"
    assert repository.creates[0]["access_token"] == "user-token"
    assert repository.creates[0]["content_hash"] == hashlib.sha256(
        b"Company handbook"
    ).hexdigest()
    assert ingestion.calls == []


def test_upload_fails_before_storage_or_document_writes_when_queue_is_unavailable():
    client, repository, ingestion, _, queue = build_client(queue_available=False)
    response = client.post(
        f"/v1/knowledge/documents?organization_id={repository.organization_id}&filename=notes.txt",
        content=b"Notes",
        headers={"Authorization": "Bearer user-token", "Content-Type": "text/plain"},
    )

    assert response.status_code == 503
    assert repository.uploads == []
    assert repository.creates == []
    assert repository.deletes == []
    assert ingestion.calls == []


def test_upload_cleans_storage_object_when_document_creation_fails():
    client, repository, ingestion, _, _ = build_client(create_error=ValueError("db failure"))
    response = client.post(
        f"/v1/knowledge/documents?organization_id={repository.organization_id}&filename=notes.txt",
        content=b"Notes",
        headers={"Authorization": "Bearer user-token", "Content-Type": "text/plain"},
    )
    assert response.status_code == 502
    assert len(repository.uploads) == 1
    assert len(repository.deletes) == 1
    assert ingestion.calls == []


def test_upload_returns_document_id_when_ingestion_fails():
    client, repository, ingestion, _, queue = build_client(queue_error=ValueError("queue unavailable"))
    response = client.post(
        f"/v1/knowledge/documents?organization_id={repository.organization_id}&filename=notes.txt",
        content=b"Notes",
        headers={"Authorization": "Bearer user-token", "Content-Type": "text/plain"},
    )
    assert response.status_code == 502
    assert response.json()["detail"]["document_id"]
    assert response.json()["detail"]["status"] == "pending"
    assert ingestion.calls == []
    assert len(queue.calls) == 1


def test_upload_rejects_unauthenticated_request():
    client, repository, _, _, _ = build_client()
    response = client.post(
        f"/v1/knowledge/documents?organization_id={repository.organization_id}&filename=notes.txt",
        content=b"Notes",
    )
    assert response.status_code in {401, 403}
    assert repository.uploads == []


def test_document_status_endpoint_is_tenant_scoped():
    client, repository, _, _, _ = build_client()
    document_id = uuid4()
    response = client.get(
        f"/v1/knowledge/documents/{document_id}/status?organization_id={repository.organization_id}",
        headers={"Authorization": "Bearer user-token"},
    )
    assert response.status_code == 200
    assert response.json()["document_status"] == "processing"
    assert response.json()["job_status"] == "processing"
    assert response.json()["attempts"] == 2
    assert repository.statuses[0]["document_id"] == document_id
    assert repository.statuses[0]["access_token"] == "user-token"


def test_requeue_endpoint_uses_authenticated_idempotent_queue():
    client, repository, _, _, queue = build_client()
    document_id = uuid4()
    response = client.post(
        f"/v1/knowledge/documents/{document_id}/queue?organization_id={repository.organization_id}",
        headers={"Authorization": "Bearer user-token"},
    )
    assert response.status_code == 202
    assert response.json()["status"] == "queued"
    assert response.json()["job_id"]
    assert queue.calls[0]["document_id"] == document_id
    assert queue.calls[0]["access_token"] == "user-token"



def test_internal_knowledge_worker_endpoint_requires_secret_and_runs_bounded_batch():
    class WorkerFake:
        def __init__(self):
            self.limits = []

        async def run_batch(self, *, limit):
            self.limits.append(limit)
            return KnowledgeWorkerBatchResult(
                claimed=limit, completed=limit - 1, failed=0, deferred=1
            )

    worker = WorkerFake()
    runtime = KnowledgeRuntime(
        repository=object(),
        ingestion=object(),
        search=object(),
        worker=worker,
    )
    client = TestClient(create_app(
        supabase_client=object(),
        knowledge_runtime=runtime,
        knowledge_worker_webhook_key="w" * 40,
    ))

    denied = client.post(
        "/internal/knowledge/run-batch?limit=3",
        headers={"X-DANG-Knowledge-Worker-Key": "wrong"},
    )
    assert denied.status_code == 401
    assert worker.limits == []

    accepted = client.post(
        "/internal/knowledge/run-batch?limit=3",
        headers={"X-DANG-Knowledge-Worker-Key": "w" * 40},
    )
    assert accepted.status_code == 200
    assert accepted.json() == {
        "claimed": 3,
        "completed": 2,
        "failed": 0,
        "deferred": 1,
    }
    assert worker.limits == [3]


def test_internal_knowledge_worker_endpoint_is_unavailable_without_worker_secret():
    runtime = KnowledgeRuntime(
        repository=object(),
        ingestion=object(),
        search=object(),
        worker=object(),
    )
    client = TestClient(create_app(
        supabase_client=object(),
        knowledge_runtime=runtime,
        knowledge_worker_webhook_key=None,
    ))
    response = client.post(
        "/internal/knowledge/run-batch",
        headers={"X-DANG-Knowledge-Worker-Key": "anything"},
    )
    assert response.status_code == 503



def test_jpeg_and_png_uploads_preserve_image_metadata_and_enqueue_for_worker():
    import io

    from PIL import Image

    def run_upload(filename, content_type, image_format):
        image_buffer = io.BytesIO()
        Image.new("RGB", (8, 8), "white").save(image_buffer, format=image_format)
        image_bytes = image_buffer.getvalue()
        client, repository, ingestion, _, queue = build_client()
        response = client.post(
            f"/v1/knowledge/documents?organization_id={repository.organization_id}&filename={filename}",
            content=image_bytes,
            headers={
                "Authorization": "Bearer user-token",
                "Content-Type": content_type,
            },
        )

        assert response.status_code == 202
        assert response.json()["status"] == "queued"
        assert len(queue.calls) == 1
        assert repository.uploads[0]["content"] == image_bytes
        assert repository.uploads[0]["content_type"] == content_type
        assert repository.creates[0]["metadata"]["filename"] == filename
        assert repository.creates[0]["metadata"]["content_type"] == content_type
        assert ingestion.calls == []

    for filename, content_type, image_format in [
        ("inventory.jpg", "image/jpeg", "JPEG"),
        ("inventory.jpeg", "image/jpeg", "JPEG"),
        ("inventory.png", "image/png", "PNG"),
    ]:
        run_upload(filename, content_type, image_format)
