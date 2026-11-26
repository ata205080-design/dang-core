import hashlib
from uuid import uuid4

from fastapi.testclient import TestClient

from dang.app import create_app
from dang.knowledge.contracts import KnowledgeSearchResult
from dang.knowledge.ingestion import IngestionResult
from dang.knowledge.runtime import KnowledgeRuntime


class RepositoryFake:
    def __init__(self):
        self.claims = []
        self.failures = []
        self.uploads = []
        self.creates = []
        self.deletes = []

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


def build_client(*, error=None, max_upload_bytes=1024, create_error=None, queue_error=None):
    repository = RepositoryFake()
    repository.organization_id = uuid4()
    if create_error:
        async def fail_create(**kwargs):
            raise create_error
        repository.create_document = fail_create
    ingestion = IngestionFake(error)
    queue = QueueFake(queue_error)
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
