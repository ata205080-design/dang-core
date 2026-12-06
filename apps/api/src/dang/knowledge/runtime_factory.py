from __future__ import annotations

import os
from pathlib import Path

from dang.integrations.clamav import ClamAVScanner
from dang.integrations.ocrmypdf import OCRmyPDFProcessor
from dang.integrations.supabase_rest import SupabaseRestClient
from dang.knowledge.extractors import DocumentTextExtractor
from dang.knowledge.google import GoogleGeminiEmbeddingProvider, GoogleGeminiLanguageDetector
from dang.knowledge.ingestion import KnowledgeIngestionPipeline, TokenAwareChunker
from dang.knowledge.ocr import (
    OCRDocumentTextExtractor,
    TesseractImageOCRProvider,
    TesseractPdfOCRProvider,
    validate_tesseract_languages,
)
from dang.knowledge.queue import SupabaseKnowledgeIngestionQueue
from dang.knowledge.reranker import TEIReranker
from dang.knowledge.retrieval import HybridKnowledgeSearch
from dang.knowledge.runtime import KnowledgeRuntime
from dang.knowledge.supabase_repository import SupabaseKnowledgeRepository
from dang.knowledge.tokenizer import LocalTokenizerCodec
from dang.knowledge.worker import KnowledgeIngestionWorker

KNOWLEDGE_EMBEDDING_DIMENSIONS = 1024


def _integer_setting(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw_value = os.getenv(name, str(default))
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc
    if not minimum <= value <= maximum:
        raise RuntimeError(f"{name} must be between {minimum} and {maximum}")
    return value


def build_pdf_ocr_components(
    *,
    engine: str,
    languages: str,
    timeout_seconds: float,
    max_input_bytes: int,
    max_output_bytes: int,
    max_pages: int,
    max_expanded_bytes: int,
    ocrmypdf_binary: str = "ocrmypdf",
    tesseract_binary: str = "tesseract",
    tesseract_dpi: int = 200,
) -> tuple[DocumentTextExtractor, OCRmyPDFProcessor | None]:
    normalized_engine = engine.strip().lower()
    if normalized_engine == "ocrmypdf":
        extractor = DocumentTextExtractor(
            max_bytes=max(max_input_bytes, max_output_bytes),
            max_expanded_bytes=max_expanded_bytes,
        )
        processor = OCRmyPDFProcessor(
            executable=ocrmypdf_binary,
            languages=languages,
            timeout_seconds=timeout_seconds,
            max_input_bytes=max_input_bytes,
            max_output_bytes=max_output_bytes,
            max_pages=max_pages,
        )
        return extractor, processor
    if normalized_engine == "tesseract":
        extractor = OCRDocumentTextExtractor(
            max_bytes=max_input_bytes,
            max_expanded_bytes=max_expanded_bytes,
            ocr_provider=TesseractPdfOCRProvider(
                binary=tesseract_binary,
                timeout_seconds=min(timeout_seconds, 60),
                dpi=tesseract_dpi,
                max_output_bytes=min(max_output_bytes, 2_000_000),
            ),
            ocr_languages=languages,
            max_ocr_pages=max_pages,
            max_ocr_seconds=timeout_seconds,
        )
        return extractor, None
    raise RuntimeError("DANG_OCR_ENGINE must be ocrmypdf or tesseract")


def build_knowledge_runtime(
    *,
    supabase_client: SupabaseRestClient,
) -> KnowledgeRuntime:
    """Build the knowledge runtime with mandatory malware scanning and PDF OCR."""
    gemini_api_key = os.getenv("GEMINI_API_KEY", "").strip()
    tokenizer_path = os.getenv("DANG_TOKENIZER_JSON", "").strip()
    clamav_host = os.getenv("DANG_CLAMAV_HOST", "").strip()
    if not tokenizer_path:
        raise RuntimeError("DANG_TOKENIZER_JSON must point to a local tokenizer.json file")
    if not clamav_host:
        raise RuntimeError("DANG_CLAMAV_HOST must be configured when knowledge ingestion is enabled")

    dimensions = _integer_setting(
        "DANG_EMBEDDING_DIMENSIONS",
        KNOWLEDGE_EMBEDDING_DIMENSIONS,
        minimum=1,
        maximum=4096,
    )
    if dimensions != KNOWLEDGE_EMBEDDING_DIMENSIONS:
        raise RuntimeError(
            "The current Supabase knowledge schema requires exactly 1024 embedding dimensions"
        )
    if not gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY must be configured for Google Gemini knowledge models")
    batch_size = _integer_setting("DANG_EMBEDDING_BATCH_SIZE", 4, minimum=1, maximum=16)
    chunk_tokens = _integer_setting("DANG_CHUNK_TOKENS", 700, minimum=1, maximum=8192)
    overlap_tokens = _integer_setting(
        "DANG_CHUNK_OVERLAP_TOKENS", 120, minimum=0, maximum=8191
    )
    if overlap_tokens >= chunk_tokens:
        raise RuntimeError("DANG_CHUNK_OVERLAP_TOKENS must be smaller than DANG_CHUNK_TOKENS")
    max_upload_bytes = _integer_setting(
        "DANG_KNOWLEDGE_MAX_UPLOAD_BYTES",
        25 * 1024 * 1024,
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
    ocr_timeout = float(os.getenv("DANG_OCR_TIMEOUT_SECONDS", "300"))
    ocr_output_bytes = _integer_setting(
        "DANG_OCR_MAX_OUTPUT_BYTES",
        100 * 1024 * 1024,
        minimum=1024,
        maximum=500 * 1024 * 1024,
    )
    ocr_max_pages = _integer_setting(
        "DANG_OCR_MAX_PAGES", 100, minimum=1, maximum=500
    )
    ocr_dpi = _integer_setting("DANG_OCR_DPI", 200, minimum=100, maximum=300)
    ocr_engine = os.getenv("DANG_OCR_ENGINE", "ocrmypdf").strip().lower()
    ocr_languages = os.getenv("DANG_OCR_LANGUAGES", "").strip()
    if not ocr_languages:
        raise RuntimeError("DANG_OCR_LANGUAGES must not be empty")
    validate_tesseract_languages(
        os.getenv("DANG_TESSERACT_BIN", "tesseract").strip(),
        ocr_languages,
    )

    scanner = ClamAVScanner(
        host=clamav_host,
        port=scanner_port,
        timeout_seconds=scanner_timeout,
        max_scan_bytes=max_upload_bytes,
    )
    tokenizer = LocalTokenizerCodec(Path(tokenizer_path))
    embedding_model = os.getenv("DANG_GEMINI_EMBEDDING_MODEL", "gemini-embedding-2").strip()
    language_model = os.getenv("DANG_GEMINI_LANGUAGE_MODEL", "gemini-3.1-flash-lite").strip()
    embeddings = GoogleGeminiEmbeddingProvider(
        api_key=gemini_api_key,
        model=embedding_model,
        dimensions=dimensions,
        max_concurrency=batch_size,
    )
    language_detector = GoogleGeminiLanguageDetector(
        api_key=gemini_api_key,
        model=language_model,
    )
    repository = SupabaseKnowledgeRepository(supabase_client)
    extractor, pdf_ocr = build_pdf_ocr_components(
        engine=ocr_engine,
        languages=ocr_languages,
        timeout_seconds=ocr_timeout,
        max_input_bytes=max_upload_bytes,
        max_output_bytes=ocr_output_bytes,
        max_pages=ocr_max_pages,
        max_expanded_bytes=max_expanded_bytes,
        ocrmypdf_binary=os.getenv("DANG_OCRMYPDF_BIN", "ocrmypdf").strip(),
        tesseract_binary=os.getenv("DANG_TESSERACT_BIN", "tesseract").strip(),
        tesseract_dpi=ocr_dpi,
    )
    chunker = TokenAwareChunker(
        tokenizer=tokenizer,
        chunk_tokens=chunk_tokens,
        overlap_tokens=overlap_tokens,
    )
    image_ocr = TesseractImageOCRProvider(
        binary=os.getenv("DANG_TESSERACT_BIN", "tesseract").strip(),
        languages=ocr_languages,
        timeout_seconds=min(ocr_timeout, 60),
        dpi=ocr_dpi,
        max_output_bytes=min(ocr_output_bytes, 4 * 1024 * 1024),
        max_input_bytes=max_upload_bytes,
    )
    ingestion = KnowledgeIngestionPipeline(
        extractor=extractor,
        chunker=chunker,
        embeddings=embeddings,
        repository=repository,
        embedding_dimensions=dimensions,
        malware_scanner=scanner,
        pdf_ocr=pdf_ocr,
        image_ocr=image_ocr,
        language_detector=language_detector,
    )
    reranker_url = os.getenv("DANG_RERANKER_URL", "").strip()
    reranker = None
    if reranker_url:
        allow_insecure_reranker_http = (
            os.getenv("DANG_RERANKER_ALLOW_INSECURE_HTTP", "false").strip().lower()
            == "true"
        )
        reranker = TEIReranker(
            base_url=reranker_url,
            api_key=os.getenv("DANG_RERANKER_API_KEY", "").strip() or None,
            allow_insecure_http=allow_insecure_reranker_http,
            timeout_seconds=float(os.getenv("DANG_RERANKER_TIMEOUT_SECONDS", "30")),
            max_candidates=_integer_setting(
                "DANG_RERANKER_MAX_CANDIDATES", 200, minimum=1, maximum=200
            ),
        )
    search = HybridKnowledgeSearch(
        repository=repository,
        embeddings=embeddings,
        reranker=reranker,
        embedding_dimensions=dimensions,
    )
    queue = SupabaseKnowledgeIngestionQueue(supabase_client)
    worker = KnowledgeIngestionWorker(
        queue=queue,
        client=supabase_client,
        ingestion=ingestion,
        worker_id=os.getenv("DANG_KNOWLEDGE_WORKER_ID", "dang-knowledge-worker").strip(),
        max_file_bytes=max_upload_bytes,
        lease_seconds=_integer_setting(
            "DANG_KNOWLEDGE_WORKER_LEASE_SECONDS", 600, minimum=30, maximum=1800
        ),
        heartbeat_interval_seconds=float(
            os.getenv("DANG_KNOWLEDGE_WORKER_HEARTBEAT_SECONDS", "120")
        ),
        max_concurrency=_integer_setting(
            "DANG_KNOWLEDGE_WORKER_CONCURRENCY", 4, minimum=1, maximum=10
        ),
    )
    return KnowledgeRuntime(
        repository=repository,
        ingestion=ingestion,
        search=search,
        queue=queue,
        worker=worker,
        max_upload_bytes=max_upload_bytes,
    )
