from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from dang.knowledge.contracts import KnowledgeSearchResult


class KnowledgeSearch(Protocol):
    async def search(
        self,
        *,
        organization_id: UUID,
        query: str,
        limit: int,
        access_token: str | None = None,
    ) -> KnowledgeSearchResult: ...


@dataclass(frozen=True)
class RetrievalEvaluationCase:
    organization_id: UUID
    query: str
    language: str
    relevant_chunk_ids: frozenset[UUID]


@dataclass(frozen=True)
class RetrievalMetrics:
    query_count: int
    recall_at_k: float
    precision_at_k: float
    mean_reciprocal_rank: float
    normalized_discounted_cumulative_gain: float
    degraded_query_count: int
    cross_tenant_leakage_count: int


@dataclass(frozen=True)
class RetrievalEvaluationReport:
    k: int
    overall: RetrievalMetrics
    by_language: dict[str, RetrievalMetrics]


class KnowledgeRetrievalEvaluator:
    """Offline relevance evaluator for the production hybrid retrieval interface."""

    def __init__(self, search: KnowledgeSearch) -> None:
        self._search = search

    async def evaluate(
        self,
        cases: Sequence[RetrievalEvaluationCase],
        *,
        k: int = 5,
        access_token: str | None = None,
    ) -> RetrievalEvaluationReport:
        if not cases:
            raise ValueError("Retrieval evaluation requires at least one case")
        if not 1 <= k <= 50:
            raise ValueError("Retrieval evaluation k must be between 1 and 50")
        for case in cases:
            if not case.query.strip():
                raise ValueError("Evaluation query cannot be empty")
            if not case.language.strip():
                raise ValueError("Evaluation language cannot be empty")
            if not case.relevant_chunk_ids:
                raise ValueError("Every evaluation case must include relevant chunk IDs")

        scores: list[tuple[str, tuple[float, float, float, float, int, int]]] = []
        for case in cases:
            result = await self._search.search(
                organization_id=case.organization_id,
                query=case.query,
                limit=k,
                access_token=access_token,
            )
            ranked_ids: list[UUID] = []
            seen: set[UUID] = set()
            cross_tenant_leakage_count = 0
            for hit in result.hits:
                # Treat tenant identity as part of the evaluation boundary, not
                # merely as a promise made by the search implementation.
                if hit.organization_id != case.organization_id:
                    cross_tenant_leakage_count += 1
                    continue
                if hit.chunk_id not in seen:
                    seen.add(hit.chunk_id)
                    ranked_ids.append(hit.chunk_id)
                if len(ranked_ids) == k:
                    break

            relevant = case.relevant_chunk_ids
            relevant_ranks = [
                rank
                for rank, chunk_id in enumerate(ranked_ids, start=1)
                if chunk_id in relevant
            ]
            found_count = len(relevant_ranks)
            recall = found_count / len(relevant)
            precision = found_count / k
            reciprocal_rank = 1 / relevant_ranks[0] if relevant_ranks else 0.0
            dcg = sum(
                1 / math.log2(rank + 1)
                for rank in relevant_ranks
            )
            ideal_count = min(len(relevant), k)
            idcg = sum(
                1 / math.log2(rank + 1)
                for rank in range(1, ideal_count + 1)
            )
            ndcg = dcg / idcg if idcg else 0.0
            scores.append(
                (
                    case.language.strip().lower(),
                    (
                        recall,
                        precision,
                        reciprocal_rank,
                        ndcg,
                        int(bool(result.degraded_sources)),
                        cross_tenant_leakage_count,
                    ),
                )
            )

        overall = _aggregate([score for _, score in scores])
        language_scores: dict[str, list[tuple[float, float, float, float, int, int]]] = defaultdict(list)
        for language, score in scores:
            language_scores[language].append(score)
        by_language = {
            language: _aggregate(language_scores[language])
            for language in sorted(language_scores)
        }
        return RetrievalEvaluationReport(k=k, overall=overall, by_language=by_language)


def _aggregate(
    scores: Sequence[tuple[float, float, float, float, int, int]],
) -> RetrievalMetrics:
    if not scores:
        raise ValueError("Cannot aggregate an empty evaluation set")
    count = len(scores)
    return RetrievalMetrics(
        query_count=count,
        recall_at_k=sum(score[0] for score in scores) / count,
        precision_at_k=sum(score[1] for score in scores) / count,
        mean_reciprocal_rank=sum(score[2] for score in scores) / count,
        normalized_discounted_cumulative_gain=sum(
            score[3] for score in scores
        ) / count,
        degraded_query_count=sum(score[4] for score in scores),
        cross_tenant_leakage_count=sum(score[5] for score in scores),
    )
