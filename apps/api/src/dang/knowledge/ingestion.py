from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from dang.knowledge.extractors import DocumentTextExtractor


class TokenCodec(Protocol):
    def encode(self, text: str) -> Sequence[int]: ...

    def decode(self, tokens: Sequence[int]) -> str: ...


class DocumentEmbeddingProvider(Protocol):
    async def embed_documents(
        self, texts: Sequence[str]
    ) -> Sequence[Sequence[float]]: ...


class KnowledgeIngestionRepository(Protocol):
    async def replace_document_chunks(
        self,
        *,
        organization_id: UUID,
        document_id: UUID,
        chunks: Sequence[dict],
    ) -> None:
        """Atomically replace chunks and mark the document ready in one transaction."""
        ...


@dataclass(frozen=True)
class ChunkDraft:
    ordinal: int
    content: str
    token_count: int


@dataclass(frozen=True)
class IngestionResult:
    organization_id: UUID
    document_id: UUID
    chunk_count: int
    embedding_dimensions: int


class TokenAwareChunker:
    def __init__(
        self,
        *,
        tokenizer: TokenCodec,
        chunk_tokens: int = 700,
        overlap_tokens: int = 120,
    ) -> None:
        if chunk_tokens < 1:
            raise ValueError("Chunk token size must be positive")
        if overlap_tokens < 0 or overlap_tokens >= chunk_tokens:
            raise ValueError("Overlap must be non-negative and smaller than chunk size")
        self._tokenizer = tokenizer
        self._chunk_tokens = chunk_tokens
        self._overlap_tokens = overlap_tokens

    def split(self, text: str) -> list[ChunkDraft]:
        tokens = list(self._tokenizer.encode(text))
        if not tokens:
            raise ValueError("Cannot chunk empty token sequence")

        chunks: list[ChunkDraft] = []
        start = 0
        while start < len(tokens):
            end = min(start + self._chunk_tokens, len(tokens))
            piece = self._tokenizer.decode(tokens[start:end]).strip()
            if piece:
                chunks.append(
                    ChunkDraft(
                        ordinal=len(chunks),
                        content=piece,
                        token_count=end - start,
                    )
                )
            if end == len(tokens):
                break
            next_start = end - self._overlap_tokens
            if next_start <= start:
                raise RuntimeError("Chunker failed to make forward progress")
            start = next_start
        if not chunks:
            raise ValueError("Document produced no non-empty chunks")
        return chunks


class KnowledgeIngestionPipeline:
    def __init__(
        self,
        *,
        extractor: DocumentTextExtractor,
        chunker: TokenAwareChunker,
        embeddings: DocumentEmbeddingProvider,
        repository: KnowledgeIngestionRepository,
        embedding_dimensions: int = 1024,
    ) -> None:
        if embedding_dimensions < 1:
            raise ValueError("Embedding dimensions must be positive")
        self._extractor = extractor
        self._chunker = chunker
        self._embeddings = embeddings
        self._repository = repository
        self._embedding_dimensions = embedding_dimensions

    async def ingest(
        self,
        *,
        organization_id: UUID,
        document_id: UUID,
        filename: str,
        content: bytes,
        content_type: str | None = None,
    ) -> IngestionResult:
        if not filename.strip():
            raise ValueError("Document filename is required")
        text = self._extractor.extract(
            content=content,
            filename=filename,
            content_type=content_type,
        )
        chunks = self._chunker.split(text)
        vectors = await self._embeddings.embed_documents(
            [chunk.content for chunk in chunks]
        )
        if len(vectors) != len(chunks):
            raise ValueError("Embedding provider returned a different number of vectors")
        if any(len(vector) != self._embedding_dimensions for vector in vectors):
            raise ValueError("Embedding provider returned an unexpected vector dimension")
        if any(
            not isinstance(value, (int, float))
            for vector in vectors
            for value in vector
        ):
            raise TypeError("Embedding provider returned a non-numeric vector value")

        persisted_chunks = [
            {
                "ordinal": chunk.ordinal,
                "content": chunk.content,
                "token_count": chunk.token_count,
                "embedding": [float(value) for value in vector],
            }
            for chunk, vector in zip(chunks, vectors, strict=True)
        ]
        await self._repository.replace_document_chunks(
            organization_id=organization_id,
            document_id=document_id,
            chunks=persisted_chunks,
        )
        return IngestionResult(
            organization_id=organization_id,
            document_id=document_id,
            chunk_count=len(chunks),
            embedding_dimensions=self._embedding_dimensions,
        )
