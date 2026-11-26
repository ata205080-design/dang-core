from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID


class KnowledgeRetrievalError(RuntimeError):
    """Expected repository-level failure for a retrieval channel."""


@dataclass(frozen=True)
class KnowledgeWorkerLease:
    job_id: UUID
    lease_token: UUID

    def __post_init__(self) -> None:
        if self.job_id.int == 0 or self.lease_token.int == 0:
            raise ValueError("Knowledge worker lease identifiers must be non-zero UUIDs")


@dataclass(frozen=True)
class KnowledgeHit:
    organization_id: UUID
    chunk_id: UUID
    document_id: UUID
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)
    score: float = 0.0


class KnowledgeRepository(Protocol):
    async def search_dense(
        self, *, organization_id: UUID, embedding: Sequence[float], limit: int,
        document_id: UUID | None = None, access_token: str | None = None,
    ) -> Sequence[KnowledgeHit]: ...

    async def search_lexical(
        self, *, organization_id: UUID, query: str, limit: int,
        document_id: UUID | None = None, access_token: str | None = None,
    ) -> Sequence[KnowledgeHit]: ...


class QueryEmbeddingProvider(Protocol):
    async def embed_query(self, text: str) -> Sequence[float]: ...


class KnowledgeReranker(Protocol):
    async def rerank(
        self, *, query: str, hits: Sequence[KnowledgeHit], limit: int,
    ) -> Sequence[KnowledgeHit]: ...


@dataclass(frozen=True)
class KnowledgeSearchResult:
    hits: tuple[KnowledgeHit, ...]
    degraded_sources: tuple[str, ...] = ()
