from uuid import uuid4

import pytest

from dang.knowledge.contracts import KnowledgeHit, KnowledgeSearchResult
from dang.knowledge.evaluation import (
    KnowledgeEvaluationCase,
    evaluate_knowledge_retrieval,
)


class SearchFake:
    def __init__(self, rankings):
        self.rankings = rankings
        self.calls = []

    async def search(self, **kwargs):
        self.calls.append(kwargs)
        return KnowledgeSearchResult(
            tuple(
                KnowledgeHit(
                    organization_id=kwargs["organization_id"],
                    chunk_id=chunk_id,
                    document_id=uuid4(),
                    content="retrieved",
                )
                for chunk_id in self.rankings[kwargs["query"]]
            )
        )


def test_evaluation_case_requires_valid_language_and_judged_relevance():
    with pytest.raises(ValueError, match="ISO 639"):
        KnowledgeEvaluationCase(
            case_id="fa-1",
            language="FA",
            query="سیاست مرخصی",
            relevance={uuid4(): 3},
        )
    with pytest.raises(ValueError, match="positive relevance"):
        KnowledgeEvaluationCase(
            case_id="en-1",
            language="en",
            query="leave policy",
            relevance={uuid4(): 0},
        )


@pytest.mark.asyncio
async def test_multilingual_evaluation_reports_macro_metrics_per_language():
    organization_id = uuid4()
    fa_relevant, en_relevant, ar_relevant = uuid4(), uuid4(), uuid4()
    cases = [
        KnowledgeEvaluationCase(
            case_id="fa-001",
            language="fa",
            query="سیاست مرخصی",
            relevance={fa_relevant: 3},
        ),
        KnowledgeEvaluationCase(
            case_id="en-001",
            language="en",
            query="leave policy",
            relevance={en_relevant: 3},
        ),
        KnowledgeEvaluationCase(
            case_id="ar-001",
            language="ar",
            query="سياسة الإجازات",
            relevance={ar_relevant: 3},
        ),
    ]
    search = SearchFake(
        {
            "سیاست مرخصی": [fa_relevant],
            "leave policy": [uuid4(), en_relevant],
            "سياسة الإجازات": [],
        }
    )

    report = await evaluate_knowledge_retrieval(
        cases=cases,
        search=search,
        organization_id=organization_id,
        k=2,
        concurrency=2,
    )

    assert report.evaluated_cases == 3
    assert set(report.by_language) == {"ar", "en", "fa"}
    assert report.by_language["fa"].recall_at_k == 1.0
    assert report.by_language["en"].recall_at_k == 1.0
    assert report.by_language["en"].reciprocal_rank == 0.5
    assert report.by_language["ar"].recall_at_k == 0.0
    assert report.overall.recall_at_k == pytest.approx(2 / 3)
    assert all(call["organization_id"] == organization_id for call in search.calls)


@pytest.mark.asyncio
async def test_evaluation_uses_document_filter_and_bounded_concurrency():
    organization_id, document_id, relevant = uuid4(), uuid4(), uuid4()
    case = KnowledgeEvaluationCase(
        case_id="fa-doc",
        language="fa",
        query="راهنمای منابع انسانی",
        relevance={relevant: 2},
        document_id=document_id,
    )
    search = SearchFake({case.query: [relevant]})
    report = await evaluate_knowledge_retrieval(
        cases=[case],
        search=search,
        organization_id=organization_id,
        k=1,
        concurrency=1,
    )
    assert report.overall.ndcg_at_k == 1.0
    assert search.calls[0]["document_id"] == document_id


@pytest.mark.asyncio
async def test_evaluation_rejects_duplicate_case_ids_and_invalid_limits():
    case = KnowledgeEvaluationCase(
        case_id="same",
        language="en",
        query="access policy",
        relevance={uuid4(): 1},
    )
    with pytest.raises(ValueError, match="unique"):
        await evaluate_knowledge_retrieval(
            cases=[case, case],
            search=SearchFake({}),
            organization_id=uuid4(),
        )
    with pytest.raises(ValueError, match="between 1 and 50"):
        await evaluate_knowledge_retrieval(
            cases=[case],
            search=SearchFake({}),
            organization_id=uuid4(),
            k=0,
        )
