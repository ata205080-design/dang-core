from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace
from math import isfinite
from uuid import UUID

import httpx

from dang.knowledge.contracts import (
    KnowledgeHit,
    KnowledgeRepository,
    KnowledgeReranker,
    KnowledgeRetrievalError,
    KnowledgeSearchResult,
    QueryEmbeddingProvider,
)


class HybridKnowledgeSearch:
    """Tenant-scoped dense + lexical retrieval with reciprocal-rank fusion."""

    def __init__(
        self, *, repository: KnowledgeRepository, embeddings: QueryEmbeddingProvider,
        reranker: KnowledgeReranker | None = None, candidate_multiplier: int = 4,
        rrf_constant: int = 60, embedding_dimensions: int = 1024,
    ) -> None:
        if not 1 <= candidate_multiplier <= 10:
            raise ValueError("Candidate multiplier must be between 1 and 10")
        if rrf_constant < 1:
            raise ValueError("RRF constant must be positive")
        if embedding_dimensions < 1:
            raise ValueError("Embedding dimensions must be positive")
        self._repository = repository
        self._embeddings = embeddings
        self._reranker = reranker
        self._candidate_multiplier = candidate_multiplier
        self._rrf_constant = rrf_constant
        self._embedding_dimensions = embedding_dimensions

    async def search(
        self, *, organization_id: UUID, query: str, limit: int = 8,
        document_id: UUID | None = None, access_token: str | None = None,
    ) -> KnowledgeSearchResult:
        normalized_query = query.strip()
        if not normalized_query:
            raise ValueError("Knowledge query cannot be empty")
        if len(normalized_query) > 4000:
            raise ValueError("Knowledge query exceeds 4000 characters")
        if not 1 <= limit <= 50:
            raise ValueError("Knowledge result limit must be between 1 and 50")
        candidate_limit = min(200, limit * self._candidate_multiplier)
        try:
            embedding = await self._embeddings.embed_query(normalized_query)
        except (httpx.HTTPError, KnowledgeRetrievalError):
            # Dense retrieval depends on the embedding service; keep lexical search available.
            dense_result = ((), True)
            lexical_result = await self._safe_lexical(
                organization_id=organization_id, query=normalized_query, limit=candidate_limit,
                document_id=document_id, access_token=access_token,
            )
        else:
            if len(embedding) != self._embedding_dimensions:
                raise ValueError(
                    f"Expected {self._embedding_dimensions} embedding dimensions, got {len(embedding)}"
                )
            dense_result, lexical_result = await asyncio.gather(
                self._safe_dense(
                    organization_id=organization_id, embedding=embedding, limit=candidate_limit,
                    document_id=document_id, access_token=access_token,
                ),
                self._safe_lexical(
                    organization_id=organization_id, query=normalized_query, limit=candidate_limit,
                    document_id=document_id, access_token=access_token,
                ),
            )
        dense_hits, dense_error = dense_result
        lexical_hits, lexical_error = lexical_result
        degraded = []
        if dense_error:
            degraded.append("dense")
        if lexical_error:
            degraded.append("lexical")
        if dense_error and lexical_error:
            raise RuntimeError("Both dense and lexical knowledge retrieval failed")
        fused = self._fuse(
            organization_id=organization_id, dense_hits=dense_hits, lexical_hits=lexical_hits,
            document_id=document_id,
        )
        if self._reranker is not None and fused:
            try:
                reranked = await self._reranker.rerank(
                    query=normalized_query, hits=fused, limit=limit
                )
            except (httpx.HTTPError, KnowledgeRetrievalError):
                degraded.append("reranker")
            else:
                validated = self._validate_reranked(fused, reranked)
                if validated:
                    fused = validated
                else:
                    degraded.append("reranker")
        return KnowledgeSearchResult(tuple(fused[:limit]), tuple(degraded))

    async def _safe_dense(self, **kwargs):
        try:
            return await self._repository.search_dense(**kwargs), False
        except KnowledgeRetrievalError:
            return (), True

    async def _safe_lexical(self, **kwargs):
        try:
            return await self._repository.search_lexical(**kwargs), False
        except KnowledgeRetrievalError:
            return (), True

    def _fuse(
        self, *, organization_id: UUID, dense_hits: Sequence[KnowledgeHit],
        lexical_hits: Sequence[KnowledgeHit], document_id: UUID | None = None,
    ) -> list[KnowledgeHit]:
        scores: dict[UUID, float] = defaultdict(float)
        canonical: dict[UUID, KnowledgeHit] = {}
        for ranked_hits in (dense_hits, lexical_hits):
            for rank, hit in enumerate(ranked_hits, start=1):
                if (
                    hit.organization_id != organization_id
                    or (document_id is not None and hit.document_id != document_id)
                ):
                    continue
                canonical.setdefault(hit.chunk_id, hit)
                scores[hit.chunk_id] += 1.0 / (self._rrf_constant + rank)
        ordered_ids = sorted(scores, key=lambda chunk_id: scores[chunk_id], reverse=True)
        return [
            KnowledgeHit(
                organization_id=canonical[item].organization_id, chunk_id=item,
                document_id=canonical[item].document_id, content=canonical[item].content,
                metadata=canonical[item].metadata, score=scores[item],
            )
            for item in ordered_ids
        ]

    @staticmethod
    def _validate_reranked(
        original: Sequence[KnowledgeHit], reranked: Sequence[KnowledgeHit],
    ) -> list[KnowledgeHit]:
        allowed = {hit.chunk_id: hit for hit in original}
        seen: set[UUID] = set()
        validated = []
        for hit in reranked:
            source = allowed.get(hit.chunk_id)
            if (
                source is None
                or hit.chunk_id in seen
                or isinstance(hit.score, bool)
                or not isinstance(hit.score, (int, float))
                or not isfinite(float(hit.score))
            ):
                continue
            seen.add(hit.chunk_id)
            validated.append(replace(source, score=float(hit.score)))
        return validated
