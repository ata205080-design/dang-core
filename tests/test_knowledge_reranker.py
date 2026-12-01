import json
from uuid import uuid4

import httpx
import pytest

from dang.knowledge.contracts import KnowledgeHit, KnowledgeRetrievalError
from dang.knowledge.reranker import TEIReranker


def make_hit(content: str) -> KnowledgeHit:
    return KnowledgeHit(
        organization_id=uuid4(),
        chunk_id=uuid4(),
        document_id=uuid4(),
        content=content,
        metadata={},
        score=0.1,
    )


@pytest.mark.asyncio
async def test_tei_reranker_sends_native_payload_and_maps_bare_array_indices():
    first, second = make_hit("policy first"), make_hit("policy second")

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rerank"
        assert request.headers["Authorization"] == "Bearer rerank-test-key"
        payload = json.loads(request.content)
        assert payload == {
            "query": "company policy",
            "texts": [first.content, second.content],
            "raw_scores": False,
            "return_text": False,
            "truncate": False,
        }
        return httpx.Response(
            200,
            json=[{"index": 1, "score": 0.2}, {"index": 0, "score": 0.9}],
        )

    reranker = TEIReranker(
        base_url="http://127.0.0.1:8080",
        api_key="rerank-test-key",
        transport=httpx.MockTransport(handler),
    )
    result = await reranker.rerank(
        query="company policy",
        hits=[first, second],
        limit=1,
    )

    assert [item.chunk_id for item in result] == [first.chunk_id]
    assert result[0].score == 0.9


def test_tei_reranker_rejects_remote_http_without_explicit_opt_in():
    with pytest.raises(ValueError, match="explicitly trusted internal HTTP"):
        TEIReranker(base_url="http://reranker:80")


@pytest.mark.asyncio
async def test_tei_reranker_rejects_duplicate_candidate_indices():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[{"index": 0, "score": 0.9}, {"index": 0, "score": 0.8}],
        )

    reranker = TEIReranker(
        base_url="http://reranker:80",
        allow_insecure_http=True,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(KnowledgeRetrievalError, match="invalid index or score"):
        await reranker.rerank(
            query="company policy",
            hits=[make_hit("first"), make_hit("second")],
            limit=2,
        )


@pytest.mark.asyncio
async def test_tei_reranker_batches_candidates_and_keeps_global_indices():
    first, second = make_hit("first passage"), make_hit("second passage")
    seen_texts = []

    async def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert len(payload["texts"]) == 1
        seen_texts.extend(payload["texts"])
        score = 0.2 if payload["texts"][0] == first.content else 0.95
        return httpx.Response(200, json=[{"index": 0, "score": score}])

    reranker = TEIReranker(
        base_url="http://127.0.0.1:8080",
        batch_size=1,
        transport=httpx.MockTransport(handler),
    )
    result = await reranker.rerank(
        query="company policy",
        hits=[first, second],
        limit=2,
    )

    assert seen_texts == [first.content, second.content]
    assert [item.chunk_id for item in result] == [second.chunk_id, first.chunk_id]
    assert [item.score for item in result] == [0.95, 0.2]
