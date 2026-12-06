from __future__ import annotations

import asyncio
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite
from typing import Protocol
from uuid import UUID

from dang.knowledge.contracts import KnowledgeWorkerLease
from dang.knowledge.extractors import DocumentTextExtractor
from dang.knowledge.malware import MalwareScanner
from dang.knowledge.ocr import PDFOCRProcessor


class TokenCodec(Protocol):
    def encode(self, text: str) -> Sequence[int]: ...
    def decode(self, tokens: Sequence[int]) -> str: ...


class DocumentEmbeddingProvider(Protocol):
    async def embed_documents(self, texts: Sequence[str]) -> Sequence[Sequence[float]]: ...


class LanguageMetadata(Protocol):
    primary_language: str
    language_tags: Sequence[str]
    script_names: Sequence[str]
    is_mixed: bool
    confidence: float
    status: str
    sampled: bool


class LanguageDetector(Protocol):
    async def detect(self, text: str) -> LanguageMetadata: ...


class ImageOCRProcessor(Protocol):
    async def extract(self, content: bytes, *, filename: str) -> str: ...


class ImageOCRProcessor(Protocol):
    async def extract(self, content: bytes, *, filename: str) -> str: ...


class KnowledgeIngestionRepository(Protocol):
    async def replace_document_chunks(
        self, *, organization_id: UUID, document_id: UUID, chunks: Sequence[dict],
        access_token: str | None = None,
        worker_lease: KnowledgeWorkerLease | None = None,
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
    language_tags: tuple[str, ...] = ()


class TokenAwareChunker:
    def __init__(
        self, *, tokenizer: TokenCodec, chunk_tokens: int = 700, overlap_tokens: int = 120,
    ) -> None:
        if chunk_tokens < 1:
            raise ValueError("Chunk token size must be positive")
        if overlap_tokens < 0 or overlap_tokens >= chunk_tokens:
            raise ValueError("Overlap must be non-negative and smaller than chunk size")
        self._tokenizer = tokenizer
        self._chunk_tokens = chunk_tokens
        self._overlap_tokens = overlap_tokens

    @staticmethod
    def _is_grapheme_extend(char: str) -> bool:
        codepoint = ord(char)
        return (
            unicodedata.combining(char) != 0
            or 0xFE00 <= codepoint <= 0xFE0F
            or 0xE0100 <= codepoint <= 0xE01EF
            or 0x1F3FB <= codepoint <= 0x1F3FF
        )

    @classmethod
    def _safe_start(cls, text: str, offset: int) -> int:
        while offset > 0 and offset < len(text):
            current = text[offset]
            previous = text[offset - 1]
            if (
                cls._is_grapheme_extend(current)
                or current == "\u200d"
                or previous == "\u200d"
            ):
                offset -= 1
                continue
            if (
                0x1F1E6 <= ord(previous) <= 0x1F1FF
                and 0x1F1E6 <= ord(current) <= 0x1F1FF
            ):
                offset -= 1
            break
        return offset

    @classmethod
    def _safe_end(cls, text: str, offset: int) -> int:
        if offset < 0 or offset > len(text):
            raise ValueError("Tokenizer returned an invalid character offset")
        while offset < len(text) and (
            text[offset] == "\u200d"
            or (offset > 0 and text[offset - 1] == "\u200d")
        ):
            if text[offset] == "\u200d":
                offset += 1
            if offset < len(text):
                offset += 1
            while offset < len(text) and cls._is_grapheme_extend(text[offset]):
                offset += 1
        while offset < len(text) and cls._is_grapheme_extend(text[offset]):
            offset += 1
        if (
            0 < offset < len(text)
            and 0x1F1E6 <= ord(text[offset - 1]) <= 0x1F1FF
            and 0x1F1E6 <= ord(text[offset]) <= 0x1F1FF
        ):
            offset += 1
        while offset < len(text) and cls._is_grapheme_extend(text[offset]):
            offset += 1
        return offset

    def split(self, text: str) -> list[ChunkDraft]:
        offset_encoder = getattr(self._tokenizer, "encode_with_offsets", None)
        if callable(offset_encoder):
            tokens, offsets = offset_encoder(text)
            tokens = list(tokens)
            offsets = list(offsets)
            if not tokens:
                raise ValueError("Cannot chunk empty token sequence")
            if len(offsets) != len(tokens):
                raise ValueError("Tokenizer returned inconsistent token offsets")
            chunks: list[ChunkDraft] = []
            start = 0
            natural_boundary = re.compile(r"[\\s。！？.!?؟؛،।]")
            while start < len(tokens):
                end = min(start + self._chunk_tokens, len(tokens))
                if end < len(tokens):
                    lower = start + max(1, int((end - start) * 0.65))
                    for candidate in range(end, lower, -1):
                        char_end = offsets[candidate - 1][1]
                        if (
                            0 < char_end <= len(text)
                            and natural_boundary.search(text[char_end - 1:char_end])
                        ):
                            end = candidate
                            break
                char_start = self._safe_start(text, offsets[start][0])
                char_end = self._safe_end(text, offsets[end - 1][1])
                piece = text[char_start:char_end].strip()
                if piece:
                    chunks.append(ChunkDraft(len(chunks), piece, end - start))
                if end == len(tokens):
                    break
                next_start = end - self._overlap_tokens
                if next_start <= start:
                    raise RuntimeError("Chunker failed to make forward progress")
                start = next_start
            if not chunks:
                raise ValueError("Document produced no non-empty chunks")
            return chunks

        # Compatibility path for existing test codecs and tokenizers without offsets.
        tokens = list(self._tokenizer.encode(text))
        if not tokens:
            raise ValueError("Cannot chunk empty token sequence")
        chunks = []
        start = 0
        while start < len(tokens):
            end = min(start + self._chunk_tokens, len(tokens))
            piece = self._tokenizer.decode(tokens[start:end]).strip()
            if piece:
                chunks.append(ChunkDraft(len(chunks), piece, end - start))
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
        self, *, extractor: DocumentTextExtractor, chunker: TokenAwareChunker,
        embeddings: DocumentEmbeddingProvider, repository: KnowledgeIngestionRepository,
        embedding_dimensions: int = 1024, malware_scanner: MalwareScanner | None = None,
        pdf_ocr: PDFOCRProcessor | None = None,
        image_ocr: ImageOCRProcessor | None = None,
        language_detector: LanguageDetector | None = None,
    ) -> None:
        if embedding_dimensions < 1:
            raise ValueError("Embedding dimensions must be positive")
        self._extractor = extractor
        self._chunker = chunker
        self._embeddings = embeddings
        self._repository = repository
        self._embedding_dimensions = embedding_dimensions
        self._malware_scanner = malware_scanner
        self._pdf_ocr = pdf_ocr
        self._image_ocr = image_ocr
        self._language_detector = language_detector

    async def ingest(
        self, *, organization_id: UUID, document_id: UUID, filename: str, content: bytes,
        content_type: str | None = None, access_token: str | None = None,
        worker_lease: KnowledgeWorkerLease | None = None,
    ) -> IngestionResult:
        if organization_id.int == 0 or document_id.int == 0:
            raise ValueError("Organization and document IDs must be non-zero UUIDs")
        if not filename.strip():
            raise ValueError("Document filename is required")
        if worker_lease is not None and access_token is not None:
            raise ValueError("Worker ingestion must not use a user access token")
        if self._malware_scanner is not None:
            await self._malware_scanner.scan(content)
        suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if suffix in {"jpg", "jpeg", "png"}:
            if self._image_ocr is None:
                raise ValueError("Image OCR is not configured")
            accepted_types = {
                "jpg": {"image/jpeg"},
                "jpeg": {"image/jpeg"},
                "png": {"image/png"},
            }[suffix]
            normalized_type = (content_type or "").split(";", 1)[0].strip().lower()
            if normalized_type and normalized_type != "application/octet-stream" and normalized_type not in accepted_types:
                raise ValueError("Image content type does not match its extension")
            text = await self._image_ocr.extract(content, filename=filename)
            if not text.strip() or len(text) > 20 * 1024 * 1024:
                raise ValueError("Image OCR returned empty or oversized text")
        else:
            extraction_content = content
            if suffix == "pdf" and self._pdf_ocr is not None:
                extraction_content = await self._pdf_ocr.process(content)
            text = await asyncio.to_thread(
                self._extractor.extract,
                content=extraction_content,
                filename=filename,
                content_type=content_type,
            )
        # Detection is metadata-only: it must never translate or rewrite source content.
        language = await self._language_detector.detect(text) if self._language_detector else None
        chunks = self._chunker.split(text)
        vectors = await self._embeddings.embed_documents([chunk.content for chunk in chunks])
        if len(vectors) != len(chunks):
            raise ValueError("Embedding provider returned a different number of vectors")
        if any(len(vector) != self._embedding_dimensions for vector in vectors):
            raise ValueError("Embedding provider returned an unexpected vector dimension")
        if any(
            not isinstance(value, (int, float)) or not isfinite(value)
            for vector in vectors for value in vector
        ):
            raise TypeError("Embedding provider returned an invalid numeric vector value")
        persisted_chunks = [
            {
                "ordinal": chunk.ordinal,
                "content": chunk.content,
                "token_count": chunk.token_count,
                "embedding": [float(value) for value in vector],
                "metadata": (
                    {
                        "language_primary": language.primary_language,
                        "language_tags": list(language.language_tags),
                        "script_names": list(language.script_names),
                        "is_mixed_language": language.is_mixed,
                        "language_confidence": language.confidence,
                        "language_detection_status": language.status,
                        "language_sampled": language.sampled,
                        "source_text_preserved": True,
                    }
                    if language is not None else {}
                ),
            }
            for chunk, vector in zip(chunks, vectors, strict=True)
        ]
        repository_arguments = {
            "organization_id": organization_id,
            "document_id": document_id,
            "chunks": persisted_chunks,
        }
        if worker_lease is not None:
            repository_arguments["worker_lease"] = worker_lease
        else:
            repository_arguments["access_token"] = access_token
        await self._repository.replace_document_chunks(**repository_arguments)
        return IngestionResult(
            organization_id, document_id, len(chunks), self._embedding_dimensions,
            tuple(language.language_tags) if language is not None else (),
        )
