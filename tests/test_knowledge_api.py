from uuid import uuid4

from fastapi.testclient import TestClient

from dang.app import create_app
from dang.knowledge.contracts import KnowledgeHit, KnowledgeSearchResult
from dang.knowledge.ingestion import IngestionResult
from dang.knowledge.runtime import KnowledgeRuntime


class RepositoryFake:
    def __init__(self):
        self.claims = []
        self.failures = []

    async def begin_document_ingestion(self, *, document_id, access_token):
        self.claims.append((document_id, access_token))
        return self.organization_id

    async def fail_document_ingestion(self, *, document_id, access_token):
        self.failures.append((document_id, access_token))
        return True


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


def build_client(*, error=None, max_upload_bytes=1024):
    repository = RepositoryFake()
    repository.organization_id = uuid4()
    ingestion = IngestionFake(error)
    runtime = KnowledgeRuntime(
        repository=repository,
        ingestion=ingestion,
        search=SearchFake(),
        max_upload_bytes=max_upload_bytes,
    )
    client = TestClient(create_app(
        supabase_client=type("SupabaseFake", (), {})(),
        knowledge_runtime=runtime,
    ))
    return client, repository, ingestion, runtime


def test_ingest_document_claims_tenant_from_database_and_passes_user_token():
    client, repository, ingestion, _ = build_client()
    document_id = uuid4()
    response = client.post(
        f"/v1/knowledge/documents/{document_id}/ingest?filename=handbook.txt",
        content=b"Company handbook",
        headers={"Authorization": "Bearer user-token", "Content-Type": "text/plain"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    assert response.json()["organization_id"] == str(repository.organization_id)
    assert repository.claims == [(document_id, "user-token")]
    assert ingestion.calls[0]["access_token"] == "user-token"
    assert ingestion.calls[0]["content"] == b"Company handbook"


def test_ingest_rejects_unauthenticated_request():
    client, _, _, _ = build_client()
    response = client.post(
        f"/v1/knowledge/documents/{uuid4()}/ingest?filename=handbook.txt",
        content=b"content",
    )
    assert response.status_code in {401, 403}


def test_ingest_rejects_oversized_content_before_claiming_document():
    client, repository, ingestion, _ = build_client(max_upload_bytes=4)
    response = client.post(
        f"/v1/knowledge/documents/{uuid4()}/ingest?filename=handbook.txt",
        content=b"12345",
        headers={"Authorization": "Bearer user-token"},
    )
    assert response.status_code == 413
    assert repository.claims == []
    assert ingestion.calls == []


def test_ingest_marks_document_failed_when_pipeline_rejects_content():
    client, repository, _, _ = build_client(error=ValueError("unsupported"))
    document_id = uuid4()
    response = client.post(
        f"/v1/knowledge/documents/{document_id}/ingest?filename=handbook.pdf",
        content=b"%PDF",
        headers={"Authorization": "Bearer user-token"},
    )
    assert response.status_code == 422
    assert repository.failures == [(document_id, "user-token")]


def test_ingest_rejects_path_like_filename():
    client, repository, _, _ = build_client()
    response = client.post(
        f"/v1/knowledge/documents/{uuid4()}/ingest?filename=..%2Fsecret.txt",
        content=b"content",
        headers={"Authorization": "Bearer user-token"},
    )
    assert response.status_code == 422
    assert repository.claims == []


def test_search_forwards_user_token_and_tenant_scope_to_search_service():
    client, _, _, runtime = build_client()
    organization_id = uuid4()
    response = client.post(
        "/v1/knowledge/search",
        json={"organization_id": str(organization_id), "query": "company policy"},
        headers={"Authorization": "Bearer user-token"},
    )
    assert response.status_code == 200
    assert response.json() == {"hits": [], "degraded_sources": []}
    assert runtime.search.kwargs["organization_id"] == organization_id
    assert runtime.search.kwargs["access_token"] == "user-token"


def test_search_rejects_unauthenticated_request():
    client, _, _, _ = build_client()
    response = client.post(
        "/v1/knowledge/search",
        json={"organization_id": str(uuid4()), "query": "policy"},
    )
    assert response.status_code in {401, 403}


def test_search_returns_provider_failure_as_gateway_error():
    client, _, _, runtime = build_client()
    async def fail_search(**kwargs):
        raise RuntimeError("provider details must not leak")
    runtime.search.search = fail_search
    response = client.post(
        "/v1/knowledge/search",
        json={"organization_id": str(uuid4()), "query": "policy"},
        headers={"Authorization": "Bearer user-token"},
    )
    assert response.status_code == 502
    assert response.json()["detail"] == "Knowledge retrieval failed"
