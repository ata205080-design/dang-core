from __future__ import annotations

import os
from pathlib import Path

from dang.integrations.clamav import ClamAVScanner
from dang.integrations.ocrmypdf import OCRmyPDFProcessor
from dang.integrations.supabase_rest import SupabaseRestClient
from dang.knowledge.embeddings import TextEmbeddingInferenceProvider
from dang.knowledge.extractors import DocumentTextExtractor
from dang.knowledge.ingestion import KnowledgeIngestionPipeline, TokenAwareChunker
from dang.knowledge.retrieval import HybridKnowledgeSearch
from dang.knowledge.runtime import KnowledgeRuntime
from dang.knowledge.supabase_repository import SupabaseKnowledgeRepository
from dang.knowledge.tokenizer import LocalTokenizerCodec


def _integer_setting(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw_value = os.getenv(name, str(default))
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc
    if not minimum <= value <= maximum:
        raise RuntimeError(f"{name} must be between {minimum} and {maximum}")
    return value


def build_knowledge_runtime(
    *,
    supabase_client: SupabaseRestClient,
) -> KnowledgeRuntime:
    """Build the knowledge runtime with mandatory malware scanning and PDF OCR."""
    embedding_url = os.getenv("DANG_EMBEDDING_BASE_URL", "").strip()
    tokenizer_path = os.getenv("DANG_TOKENIZER_JSON", "").strip()
    clamav_host = os.getenv("DANG_CLAMAV_HOST", "").strip()
    ocrmypdf_bin = os.getenv("DANG_OCRMYPDF_BIN", "ocrmypdf").strip()
    if not embedding_url:
        raise RuntimeError("DANG_EMBEDDING_BASE_URL must be configured")
    if not tokenizer_path:
        raise RuntimeError("DANG_TOKENIZER_JSON must point to a local tokenizer.json file")
    if not clamav_host:
        raise RuntimeError("DANG_CLAMAV_HOST must be configured when knowledge ingestion is enabled")
    if not ocrmypdf_bin:
        raise RuntimeError("DANG_OCRMYPDF_BIN must be configured when knowledge ingestion is enabled")

    dimensions = _integer_setting(
        "DANG_EMBEDDING_DIMENSIONS", 1024, minimum=1, maximum=4096
    )
    batch_size = _integer_setting("DANG_EMBEDDING_BATCH_SIZE", 16, minimum=1, maximum=128)
    chunk_tokens = _integer_setting("DANG_CHUNK_TOKENS", 700, minimum=1, maximum=8192)
    overlap_tokens = _integer_setting(
        "DANG_CHUNK_OVERLAP_TOKENS", 120, minimum=0, maximum=8191
    )
    if overlap_tokens >= chunk_tokens:
        raise RuntimeError("DANG_CHUNK_OVERLAP_TOKENS must be smaller than DANG_CHUNK_TOKENS")
    max_upload_bytes = _integer_setting(
        "DANG_KNOWLEDGE_MAX_UPLOAD_BYTES",
        10 * 1024 * 1024,
        minimum=1024,
        maximum=100 * 1024 * 1024,
    )
    max_expanded_bytes = _integer_setting(
        "DANG_KNOWLEDGE_MAX_EXPANDED_BYTES",
        50 * 1024 * 1024,
        minimum=1024,
        maximum=500 * 1024 * 1024,
    )
    scanner_port = _integer_setting("DANG_CLAMAV_PORT", 3310, minimum=1, maximum=65535)
    scanner_timeout = float(os.getenv("DANG_CLAMAV_TIMEOUT_SECONDS", "15"))
    ocr_timeout = float(os.getenv("DANG_OCR_TIMEOUT_SECONDS", "180"))
    ocr_output_bytes = _integer_setting(
        "DANG_OCR_MAX_OUTPUT_BYTES",
        100 * 1024 * 1024,
        minimum=1024,
        maximum=500 * 1024 * 1024,
    )
    scanner = ClamAVScanner(
        host=clamav_host,
        port=scanner_port,
        timeout_seconds=scanner_timeout,
        max_scan_bytes=max_upload_bytes,
    )

    tokenizer = LocalTokenizerCodec(Path(tokenizer_path))
    embeddings = TextEmbeddingInferenceProvider(
        base_url=embedding_url,
        dimensions=dimensions,
        api_key=os.getenv("DANG_EMBEDDING_API_KEY") or None,
        batch_size=batch_size,
    )
    repository = SupabaseKnowledgeRepository(supabase_client)
    extractor = DocumentTextExtractor(
        max_bytes=max_upload_bytes,
        max_expanded_bytes=max_expanded_bytes,
    )
    chunker = TokenAwareChunker(
        tokenizer=tokenizer,
        chunk_tokens=chunk_tokens,
        overlap_tokens=overlap_tokens,
    )
    pdf_ocr = OCRmyPDFProcessor(
        executable=ocrmypdf_bin,
        languages=os.getenv("DANG_OCR_LANGUAGES", "eng+fas+ara"),
        timeout_seconds=ocr_timeout,
        max_input_bytes=max_upload_bytes,
        max_output_bytes=ocr_output_bytes,
    )
    ingestion = KnowledgeIngestionPipeline(
        extractor=extractor,
        chunker=chunker,
        embeddings=embeddings,
        repository=repository,
        embedding_dimensions=dimensions,
        malware_scanner=scanner,
        pdf_ocr=pdf_ocr,
    )
    search = HybridKnowledgeSearch(
        repository=repository,
        embeddings=embeddings,
        embedding_dimensions=dimensions,
    )
    return KnowledgeRuntime(
        repository=repository,
        ingestion=ingestion,
        search=search,
        max_upload_bytes=max_upload_bytes,
    )
