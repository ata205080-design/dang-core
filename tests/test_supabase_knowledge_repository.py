from uuid import uuid4

import httpx
import pytest

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.knowledge.contracts import KnowledgeRetrievalError
from dang.knowledge.supabase_repository import SupabaseKnowledgeRepository


def build_client(handler):
    return SupabaseRestClient(
        project_url="https://project.supabase.co", secret_key="service-secret",
        transport=httpx.MockTransport(handler),
    )


@pytest.mark.asyncio
async def test_dense_search_uses_user_token_and_document_scope():
    organization_id, document_id = uuid4(), uuid4()
    observed = []

    def handler(request):
        observed.append(request)
        return httpx.Response(200, json=[{
            "chunk_id": str(uuid4()), "document_id": str(document_id),
            "content": "Policy text", "metadata": {"source": "manual"}, "similarity": 0.91,
        }])

    repository = SupabaseKnowledgeRepository(build_client(handler))
    hits = await repository.search_dense(
        organization_id=organization_id, embedding=[0.1] * 1024, limit=12,
        document_id=document_id, access_token="user-access-token",
    )
    assert len(hits) == 1
    assert hits[0].organization_id == organization_id
    assert hits[0].document_id == document_id
    assert observed[0].headers["Authorization"] == "Bearer user-access-token"
    assert observed[0].headers["apikey"] == "service-secret"
    assert observed[0].url.path.endswith("/rpc/search_knowledge_chunks_v2")
    assert str(document_id).encode() in observed[0].read()


@pytest.mark.asyncio
async def test_lexical_search_maps_scores_and_metadata():
    organization_id, document_id, chunk_id = uuid4(), uuid4(), uuid4()

    def handler(request):
        return httpx.Response(200, json=[{
            "chunk_id": str(chunk_id), "document_id": str(document_id),
            "content": "Company handbook", "metadata": {}, "similarity": 0.42,
        }])

    repository = SupabaseKnowledgeRepository(build_client(handler))
    hits = await repository.search_lexical(
        organization_id=organization_id, query="handbook", limit=5,
        access_token="user-access-token",
    )
    assert hits[0].chunk_id == chunk_id
    assert hits[0].score == 0.42
    assert hits[0].metadata == {}


@pytest.mark.asyncio
async def test_search_requires_verified_user_token():
    repository = SupabaseKnowledgeRepository(SupabaseRestClient(
        project_url="https://project.supabase.co", secret_key="service-secret",
    ))
    with pytest.raises(KnowledgeRetrievalError):
        await repository.search_lexical(
            organization_id=uuid4(), query="policy", limit=5,
        )


@pytest.mark.asyncio
async def test_begin_ingestion_returns_database_owned_organization_id():
    organization_id, document_id = uuid4(), uuid4()
    observed = []

    def handler(request):
        observed.append(request)
        return httpx.Response(200, json=str(organization_id))

    repository = SupabaseKnowledgeRepository(build_client(handler))
    result = await repository.begin_document_ingestion(
        document_id=document_id, access_token="user-access-token",
    )
    assert result == organization_id
    assert observed[0].url.path.endswith("/rpc/begin_knowledge_document_ingestion")
    assert observed[0].headers["Authorization"] == "Bearer user-access-token"


@pytest.mark.asyncio
async def test_failed_document_mark_returns_database_boolean():
    repository = SupabaseKnowledgeRepository(build_client(
        lambda request: httpx.Response(200, json=True),
    ))
    assert await repository.fail_document_ingestion(
        document_id=uuid4(), access_token="user-access-token",
    ) is True
