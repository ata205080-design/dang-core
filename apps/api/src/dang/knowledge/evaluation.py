from __future__ import annotations

import asyncio
import math
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from dang.knowledge.contracts import KnowledgeSearchResult


class KnowledgeSearchService(Protocol):
    async def search(
        self, *, organization_id: UUID, query: str, limit: int,
        document_id: UUID | None = None, access_token: str | None = None,
    ) -> KnowledgeSearchResult: ...


@dataclass(frozen=True)
class KnowledgeEvaluationCase:
    case_id: str
    language: str
    query: str
    relevance: Mapping[UUID, int]
    document_id: UUID | None = None

    def __post_init__(self) -> None:
        if not self.case_id.strip() or len(self.case_id) > 128:
            raise ValueError("Evaluation case ID is required and must be at most 128 characters")
        if not re.fullmatch(r"[a-z]{2,3}", self.language):
            raise ValueError("Evaluation language must be a lowercase ISO 639 code")
        if not self.query.strip() or len(self.query) > 4000:
            raise ValueError("Evaluation query must contain between 1 and 4000 characters")
        if not self.relevance:
            raise ValueError("Evaluation case must include at least one relevant chunk")
        if any(not isinstance(grade, int) or not 0 <= grade <= 3 for grade in self.relevance.values()):
            raise ValueError("Relevance grades must be integers between 0 and 3")
        if not any(grade > 0 for grade in self.relevance.values()):
            raise ValueError("Evaluation case must include a positive relevance grade")


@dataclass(frozen=True)
class RetrievalMetrics:
    recall_at_k: float
    precision_at_k: float
    reciprocal_rank: float
    ndcg_at_k: float


@dataclass(frozen=True)
class CaseEvaluation:
    case_id: str
    language: str
    metrics: RetrievalMetrics
    retrieved_chunk_ids: tuple[UUID, ...]


@dataclass(frozen=True)
class KnowledgeEvaluationReport:
    k: int
    evaluated_cases: int
    overall: RetrievalMetrics
    by_language: Mapping[str, RetrievalMetrics]
    cases: tuple[CaseEvaluation, ...]


def _metrics(
    ranked_ids: Sequence[UUID],
    relevance: Mapping[UUID, int],
    *,
    k: int,
) -> RetrievalMetrics:
    top_ids = list(ranked_ids[:k])
    relevant_ids = {chunk_id for chunk_id, grade in relevance.items() if grade > 0}
    found_ids = set(top_ids)
    recall = len(relevant_ids & found_ids) / len(relevant_ids)
    precision = len(relevant_ids & found_ids) / k
    reciprocal_rank = next(
        (1.0 / rank for rank, chunk_id in enumerate(top_ids, start=1) if chunk_id in relevant_ids),
        0.0,
    )

    def dcg(grades: Sequence[int]) -> float:
        return sum(
            (2**grade - 1) / math.log2(rank + 1)
            for rank, grade in enumerate(grades, start=1)
        )

    actual_grades = [relevance.get(chunk_id, 0) for chunk_id in top_ids]
    ideal_grades = sorted(relevance.values(), reverse=True)[:k]
    ideal_dcg = dcg(ideal_grades)
    ndcg = dcg(actual_grades) / ideal_dcg if ideal_dcg else 0.0
    return RetrievalMetrics(recall, precision, reciprocal_rank, ndcg)


def _mean_metrics(items: Sequence[RetrievalMetrics]) -> RetrievalMetrics:
    if not items:
        raise ValueError("Cannot calculate aggregate metrics without evaluation cases")
    count = len(items)
    return RetrievalMetrics(
        recall_at_k=sum(item.recall_at_k for item in items) / count,
        precision_at_k=sum(item.precision_at_k for item in items) / count,
        reciprocal_rank=sum(item.reciprocal_rank for item in items) / count,
        ndcg_at_k=sum(item.ndcg_at_k for item in items) / count,
    )


async def evaluate_knowledge_retrieval(
    *,
    cases: Sequence[KnowledgeEvaluationCase],
    search: KnowledgeSearchService,
    organization_id: UUID,
    k: int = 10,
    concurrency: int = 4,
    access_token: str | None = None,
) -> KnowledgeEvaluationReport:
    """Evaluate ranked retrieval using judged chunk IDs and graded relevance."""
    if not cases:
        raise ValueError("At least one evaluation case is required")
    if organization_id.int == 0:
        raise ValueError("Organization ID must be a non-zero UUID")
    if not 1 <= k <= 50:
        raise ValueError("Evaluation k must be between 1 and 50")
    if not 1 <= concurrency <= 32:
        raise ValueError("Evaluation concurrency must be between 1 and 32")
    case_ids = [case.case_id for case in cases]
    if len(set(case_ids)) != len(case_ids):
        raise ValueError("Evaluation case IDs must be unique")

    semaphore = asyncio.Semaphore(concurrency)

    async def evaluate_case(case: KnowledgeEvaluationCase) -> CaseEvaluation:
        async with semaphore:
            result = await search.search(
                organization_id=organization_id,
                query=case.query,
                limit=k,
                document_id=case.document_id,
                access_token=access_token,
            )
        ranked_ids = tuple(hit.chunk_id for hit in result.hits)
        return CaseEvaluation(
            case_id=case.case_id,
            language=case.language,
            metrics=_metrics(ranked_ids, case.relevance, k=k),
            retrieved_chunk_ids=ranked_ids,
        )

    evaluated = tuple(await asyncio.gather(*(evaluate_case(case) for case in cases)))
    grouped: dict[str, list[RetrievalMetrics]] = defaultdict(list)
    for item in evaluated:
        grouped[item.language].append(item.metrics)
    return KnowledgeEvaluationReport(
        k=k,
        evaluated_cases=len(evaluated),
        overall=_mean_metrics([item.metrics for item in evaluated]),
        by_language={
            language: _mean_metrics(metrics)
            for language, metrics in sorted(grouped.items())
        },
        cases=evaluated,
    )
