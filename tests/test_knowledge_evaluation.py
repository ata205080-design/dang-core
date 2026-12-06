from uuid import uuid4

import pytest

from dang.knowledge.contracts import KnowledgeHit, KnowledgeSearchResult
from dang.knowledge.evaluation import (
    KnowledgeRetrievalEvaluator,
    RetrievalEvaluationCase,
)


class SearchFake:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    async def search(self, **kwargs):
        self.calls.append(kwargs)
        return self.results.pop(0)


def hit(chunk_id, organization_id):
    return KnowledgeHit(
        organization_id=organization_id,
        chunk_id=chunk_id,
        document_id=uuid4(),
        content="Retrieved content",
    )


@pytest.mark.asyncio
async def test_retrieval_evaluator_calculates_rank_metrics_and_language_breakdown():
    organization_id = uuid4()
    relevant_a, relevant_b, relevant_c = uuid4(), uuid4(), uuid4()
    irrelevant = uuid4()
    search = SearchFake([
        KnowledgeSearchResult((
            hit(relevant_a, organization_id),
            hit(irrelevant, organization_id),
            hit(relevant_b, organization_id),
        )),
        KnowledgeSearchResult((
            hit(relevant_c, organization_id),
            hit(irrelevant, organization_id),
        ), degraded_sources=("dense",)),
    ])
    evaluator = KnowledgeRetrievalEvaluator(search)
    report = await evaluator.evaluate(
        [
            RetrievalEvaluationCase(
                organization_id=organization_id,
                query="leave policy",
                language="en",
                relevant_chunk_ids=frozenset({relevant_a, relevant_b, relevant_c}),
            ),
            RetrievalEvaluationCase(
                organization_id=organization_id,
                query="سیاست مرخصی",
                language="fa",
                relevant_chunk_ids=frozenset({relevant_c}),
            ),
        ],
        k=3,
        access_token="user-token",
    )

    assert report.k == 3
    assert report.overall.query_count == 2
    assert report.overall.recall_at_k == pytest.approx((2 / 3 + 1) / 2)
    assert report.overall.precision_at_k == pytest.approx((2 / 3 + 1 / 3) / 2)
    assert report.overall.mean_reciprocal_rank == pytest.approx(1.0)
    assert report.overall.degraded_query_count == 1
    assert report.by_language["en"].recall_at_k == pytest.approx(2 / 3)
    assert report.by_language["fa"].recall_at_k == pytest.approx(1.0)
    assert all(call["access_token"] == "user-token" for call in search.calls)


@pytest.mark.asyncio
async def test_retrieval_evaluator_excludes_hits_from_other_businesses():
    organization_id = uuid4()
    other_organization_id = uuid4()
    relevant = uuid4()
    search = SearchFake([
        KnowledgeSearchResult((
            hit(relevant, other_organization_id),
            hit(uuid4(), organization_id),
            hit(uuid4(), other_organization_id),
        ))
    ])

    report = await KnowledgeRetrievalEvaluator(search).evaluate(
        [
            RetrievalEvaluationCase(
                organization_id=organization_id,
                query="private policy",
                language="en",
                relevant_chunk_ids=frozenset({relevant}),
            )
        ],
        k=2,
    )

    assert report.overall.query_count == 1
    assert report.overall.recall_at_k == 0
    assert report.overall.precision_at_k == 0
    assert report.overall.mean_reciprocal_rank == 0
    assert report.overall.cross_tenant_leakage_count == 2
    assert report.by_language["en"].cross_tenant_leakage_count == 2
    assert search.calls[0]["organization_id"] == organization_id


@pytest.mark.asyncio
async def test_retrieval_evaluator_deduplicates_chunk_ids_in_ranked_results():
    organization_id = uuid4()
    relevant = uuid4()
    search = SearchFake([
        KnowledgeSearchResult((
            hit(relevant, organization_id),
            hit(relevant, organization_id),
            hit(uuid4(), organization_id),
        ))
    ])
    report = await KnowledgeRetrievalEvaluator(search).evaluate(
        [
            RetrievalEvaluationCase(
                organization_id=organization_id,
                query="policy",
                language="en",
                relevant_chunk_ids=frozenset({relevant}),
            )
        ],
        k=3,
    )
    assert report.overall.recall_at_k == 1
    assert report.overall.precision_at_k == pytest.approx(1 / 3)


@pytest.mark.asyncio
async def test_retrieval_evaluator_validates_cases_and_k():
    evaluator = KnowledgeRetrievalEvaluator(SearchFake([]))
    organization_id = uuid4()
    case = RetrievalEvaluationCase(
        organization_id=organization_id,
        query=" ",
        language="en",
        relevant_chunk_ids=frozenset({uuid4()}),
    )
    with pytest.raises(ValueError, match="query"):
        await evaluator.evaluate([case])
    with pytest.raises(ValueError, match="k"):
        await evaluator.evaluate(
            [
                RetrievalEvaluationCase(
                    organization_id=organization_id,
                    query="policy",
                    language="en",
                    relevant_chunk_ids=frozenset({uuid4()}),
                )
            ],
            k=0,
        )
    with pytest.raises(ValueError, match="relevant chunk"):
        await evaluator.evaluate(
            [
                RetrievalEvaluationCase(
                    organization_id=organization_id,
                    query="policy",
                    language="en",
                    relevant_chunk_ids=frozenset(),
                )
            ]
        )
