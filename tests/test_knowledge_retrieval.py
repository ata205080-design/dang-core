from dataclasses import replace
from uuid import uuid4

import httpx
import pytest

from dang.knowledge.contracts import KnowledgeHit, KnowledgeRetrievalError
from dang.knowledge.retrieval import HybridKnowledgeSearch


class EmbeddingsFake:
    async def embed_query(self, text):
        assert text == "find the policy"
        return [0.1] * 1024


class UnavailableEmbeddingsFake:
    async def embed_query(self, text):
        raise httpx.ConnectError("embedding service unavailable")


class RepositoryFake:
    def __init__(self, dense=(), lexical=(), dense_error=False, lexical_error=False):
        self.dense = dense
        self.lexical = lexical
        self.dense_error = dense_error
        self.lexical_error = lexical_error
        self.calls = []

    async def search_dense(self, **kwargs):
        self.calls.append(("dense", kwargs))
        if self.dense_error:
            raise KnowledgeRetrievalError("dense unavailable")
        return self.dense

    async def search_lexical(self, **kwargs):
        self.calls.append(("lexical", kwargs))
        if self.lexical_error:
            raise KnowledgeRetrievalError("lexical unavailable")
        return self.lexical


class RerankerFake:
    async def rerank(self, *, query, hits, limit):
        return list(reversed(hits))


def hit(org_id, chunk_id, score=0.0):
    return KnowledgeHit(
        organization_id=org_id,
        chunk_id=chunk_id,
        document_id=uuid4(),
        content=f"content-{chunk_id}",
        score=score,
    )


@pytest.mark.asyncio
async def test_hybrid_search_fuses_dense_and_lexical_rankings_and_scopes_tenant():
    organization_id, foreign_org = uuid4(), uuid4()
    shared, dense_only, lexical_only = uuid4(), uuid4(), uuid4()
    repository = RepositoryFake(
        dense=[
            hit(organization_id, shared),
            hit(organization_id, dense_only),
            hit(foreign_org, uuid4()),
        ],
        lexical=[
            hit(organization_id, shared),
            hit(organization_id, lexical_only),
        ],
    )
    service = HybridKnowledgeSearch(
        repository=repository,
        embeddings=EmbeddingsFake(),
    )

    result = await service.search(
        organization_id=organization_id,
        query="find the policy",
        limit=5,
    )

    assert len(result.hits) == 3
    assert result.hits[0].chunk_id == shared
    assert {item.organization_id for item in result.hits} == {organization_id}
    assert result.degraded_sources == ()
    assert repository.calls[0][1]["organization_id"] == organization_id
    assert repository.calls[1][1]["organization_id"] == organization_id


@pytest.mark.asyncio
async def test_hybrid_search_enforces_requested_document_scope_across_channels():
    organization_id = uuid4()
    requested_document_id, other_document_id = uuid4(), uuid4()
    permitted = replace(
        hit(organization_id, uuid4()),
        document_id=requested_document_id,
    )
    dense_foreign_document = replace(
        hit(organization_id, uuid4()),
        document_id=other_document_id,
    )
    lexical_foreign_document = replace(
        hit(organization_id, uuid4()),
        document_id=other_document_id,
    )
    repository = RepositoryFake(
        dense=[permitted, dense_foreign_document],
        lexical=[lexical_foreign_document],
    )
    service = HybridKnowledgeSearch(
        repository=repository,
        embeddings=EmbeddingsFake(),
        reranker=RerankerFake(),
    )

    result = await service.search(
        organization_id=organization_id,
        query="find the policy",
        document_id=requested_document_id,
    )

    assert [item.chunk_id for item in result.hits] == [permitted.chunk_id]
    assert all(item.document_id == requested_document_id for item in result.hits)
    assert repository.calls[0][1]["document_id"] == requested_document_id
    assert repository.calls[1][1]["document_id"] == requested_document_id


@pytest.mark.asyncio
async def test_hybrid_search_degrades_to_available_channel():
    organization_id, chunk_id = uuid4(), uuid4()
    repository = RepositoryFake(
        dense_error=True,
        lexical=[hit(organization_id, chunk_id)],
    )
    service = HybridKnowledgeSearch(
        repository=repository,
        embeddings=EmbeddingsFake(),
    )

    result = await service.search(
        organization_id=organization_id,
        query="find the policy",
    )

    assert [item.chunk_id for item in result.hits] == [chunk_id]
    assert result.degraded_sources == ("dense",)


@pytest.mark.asyncio
async def test_hybrid_search_falls_back_to_lexical_when_embedding_service_is_unavailable():
    organization_id, chunk_id = uuid4(), uuid4()
    repository = RepositoryFake(lexical=[hit(organization_id, chunk_id)])
    service = HybridKnowledgeSearch(
        repository=repository,
        embeddings=UnavailableEmbeddingsFake(),
    )

    result = await service.search(
        organization_id=organization_id,
        query="find the policy",
    )

    assert [item.chunk_id for item in result.hits] == [chunk_id]
    assert result.degraded_sources == ("dense",)
    assert [name for name, _ in repository.calls] == ["lexical"]


@pytest.mark.asyncio
async def test_hybrid_search_fails_if_both_retrieval_channels_fail():
    repository = RepositoryFake(dense_error=True, lexical_error=True)
    service = HybridKnowledgeSearch(
        repository=repository,
        embeddings=EmbeddingsFake(),
    )

    with pytest.raises(RuntimeError, match="Both dense and lexical"):
        await service.search(
            organization_id=uuid4(),
            query="find the policy",
        )


@pytest.mark.asyncio
async def test_reranker_cannot_inject_or_duplicate_unretrieved_chunks():
    organization_id, allowed_id, foreign_id = uuid4(), uuid4(), uuid4()
    repository = RepositoryFake(
        dense=[hit(organization_id, allowed_id)],
    )

    class MaliciousReranker:
        async def rerank(self, *, query, hits, limit):
            return [hits[0], hit(organization_id, foreign_id), hits[0]]

    service = HybridKnowledgeSearch(
        repository=repository,
        embeddings=EmbeddingsFake(),
        reranker=MaliciousReranker(),
    )
    result = await service.search(
        organization_id=organization_id,
        query="find the policy",
    )

    assert [item.chunk_id for item in result.hits] == [allowed_id]


@pytest.mark.asyncio
async def test_hybrid_search_validates_query_and_result_limit():
    service = HybridKnowledgeSearch(
        repository=RepositoryFake(),
        embeddings=EmbeddingsFake(),
    )
    with pytest.raises(ValueError, match="cannot be empty"):
        await service.search(organization_id=uuid4(), query="  ")
    with pytest.raises(ValueError, match="between 1 and 50"):
        await service.search(organization_id=uuid4(), query="find the policy", limit=0)


@pytest.mark.asyncio
async def test_hybrid_search_degrades_to_rrf_when_reranker_is_unavailable():
    organization_id, chunk_id = uuid4(), uuid4()
    repository = RepositoryFake(dense=[hit(organization_id, chunk_id)])

    class UnavailableReranker:
        async def rerank(self, *, query, hits, limit):
            raise httpx.ConnectError("reranker unavailable")

    service = HybridKnowledgeSearch(
        repository=repository,
        embeddings=EmbeddingsFake(),
        reranker=UnavailableReranker(),
    )
    result = await service.search(
        organization_id=organization_id,
        query="find the policy",
    )
    assert [item.chunk_id for item in result.hits] == [chunk_id]
    assert result.degraded_sources == ("reranker",)


@pytest.mark.asyncio
async def test_hybrid_search_preserves_validated_reranker_scores_and_order():
    organization_id = uuid4()
    first_id, second_id = uuid4(), uuid4()
    first, second = hit(organization_id, first_id, 0.4), hit(organization_id, second_id, 0.3)

    class ValidReranker:
        async def rerank(self, *, query, hits, limit):
            return [replace(hits[1], score=0.98), replace(hits[0], score=0.12)]

    repository = RepositoryFake(dense=[first, second])
    service = HybridKnowledgeSearch(
        repository=repository,
        embeddings=EmbeddingsFake(),
        reranker=ValidReranker(),
    )
    result = await service.search(
        organization_id=organization_id,
        query="find the policy",
        limit=2,
    )

    assert [item.chunk_id for item in result.hits] == [second_id, first_id]
    assert [item.score for item in result.hits] == [0.98, 0.12]
    assert result.degraded_sources == ()


@pytest.mark.asyncio
async def test_hybrid_search_keeps_rrf_hits_if_reranker_returns_no_valid_sources():
    organization_id, chunk_id = uuid4(), uuid4()

    class InvalidReranker:
        async def rerank(self, *, query, hits, limit):
            return [hit(organization_id, uuid4(), 0.99)]

    repository = RepositoryFake(dense=[hit(organization_id, chunk_id)])
    service = HybridKnowledgeSearch(
        repository=repository,
        embeddings=EmbeddingsFake(),
        reranker=InvalidReranker(),
    )
    result = await service.search(
        organization_id=organization_id,
        query="find the policy",
    )

    assert [item.chunk_id for item in result.hits] == [chunk_id]
    assert result.degraded_sources == ("reranker",)
