from __future__ import annotations

from pathlib import Path

from dang.core.config import Settings, get_settings
from dang.integrations.clamav import ClamAVScanner
from dang.integrations.ocrmypdf import OCRmyPDFProcessor
from dang.integrations.supabase_rest import SupabaseRestClient
from dang.knowledge.embeddings import TextEmbeddingInferenceProvider
from dang.knowledge.extractors import DocumentTextExtractor
from dang.knowledge.google import GoogleGeminiEmbeddingProvider, GoogleGeminiLanguageDetector
from dang.knowledge.ingestion import KnowledgeIngestionPipeline, TokenAwareChunker
from dang.knowledge.ocr import (
    OCRDocumentTextExtractor,
    TesseractImageOCRProvider,
    TesseractPdfOCRProvider,
)
from dang.knowledge.queue import SupabaseKnowledgeIngestionQueue
from dang.knowledge.reranker import TEIReranker
from dang.knowledge.retrieval import HybridKnowledgeSearch
from dang.knowledge.runtime import KnowledgeRuntime
from dang.knowledge.supabase_repository import SupabaseKnowledgeRepository
from dang.knowledge.tokenizer import LocalTokenizerCodec
from dang.knowledge.worker import KnowledgeIngestionWorker

KNOWLEDGE_EMBEDDING_DIMENSIONS = 1024



def build_embedding_provider(
    *, base_url: str, dimensions: int, batch_size: int, settings: Settings | None = None
) -> TextEmbeddingInferenceProvider:
    """Build the embedding adapter using an explicit private-HTTP opt-in."""
    settings = settings or get_settings()
    return TextEmbeddingInferenceProvider(
        base_url=base_url,
        dimensions=dimensions,
        api_key=settings.dang_embedding_api_key.get_secret_value() or None,
        allow_insecure_http=settings.dang_embedding_allow_insecure_http,
        batch_size=batch_size,
    )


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
    max_image_pixels: int = 20_000_000,
) -> tuple[DocumentTextExtractor, OCRmyPDFProcessor | None]:
    normalized_engine = engine.strip().lower()
    if normalized_engine == "ocrmypdf":
        extractor = DocumentTextExtractor(
            max_bytes=max(max_input_bytes, max_output_bytes),
            max_expanded_bytes=max_expanded_bytes,
            image_ocr_provider=TesseractImageOCRProvider(
                binary=tesseract_binary,
                timeout_seconds=min(timeout_seconds, 60),
                max_pixels=max_image_pixels,
                max_output_bytes=min(max_output_bytes, 2_000_000),
            ),
            ocr_languages=languages,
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
            image_ocr_provider=TesseractImageOCRProvider(
                binary=tesseract_binary,
                timeout_seconds=min(timeout_seconds, 60),
                max_pixels=max_image_pixels,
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
    settings: Settings | None = None,
) -> KnowledgeRuntime:
    """Build the knowledge runtime with malware scanning, PDF OCR, and image OCR."""
    settings = settings or get_settings()
    embedding_url = settings.dang_embedding_base_url.strip()
    embedding_provider = settings.dang_embedding_provider.strip().lower()
    gemini_api_key = (
        settings.gemini_api_key.get_secret_value().strip()
        or settings.dang_llm_gemini_api_key.get_secret_value().strip()
    )
    tokenizer_path = settings.dang_tokenizer_json.strip()
    clamav_host = settings.dang_clamav_host.strip()
    if embedding_provider not in {"gemini", "tei"}:
        raise RuntimeError("DANG_EMBEDDING_PROVIDER must be gemini or tei")
    if embedding_provider == "gemini" and not gemini_api_key:
        raise RuntimeError(
            "GEMINI_API_KEY or DANG_LLM_GEMINI_API_KEY is required for Gemini Embedding 2"
        )
    if embedding_provider == "tei" and not embedding_url:
        raise RuntimeError("DANG_EMBEDDING_BASE_URL must be configured for TEI embeddings")
    if not tokenizer_path:
        raise RuntimeError("DANG_TOKENIZER_JSON must point to a local tokenizer.json file")
    if not clamav_host:
        raise RuntimeError(
            "DANG_CLAMAV_HOST must be configured when knowledge ingestion is enabled"
        )

    dimensions = settings.dang_embedding_dimensions
    if dimensions != KNOWLEDGE_EMBEDDING_DIMENSIONS:
        raise RuntimeError(
            "The current Supabase knowledge schema requires exactly 1024 embedding dimensions"
        )
    batch_size = settings.dang_embedding_batch_size
    chunk_tokens = settings.dang_chunk_tokens
    overlap_tokens = settings.dang_chunk_overlap_tokens
    if overlap_tokens >= chunk_tokens:
        raise RuntimeError("DANG_CHUNK_OVERLAP_TOKENS must be smaller than DANG_CHUNK_TOKENS")
    max_upload_bytes = settings.dang_knowledge_max_upload_bytes
    max_expanded_bytes = settings.dang_knowledge_max_expanded_bytes
    scanner_port = settings.dang_clamav_port
    scanner_timeout = settings.dang_clamav_timeout_seconds
    ocr_timeout = settings.dang_ocr_timeout_seconds
    ocr_output_bytes = settings.dang_ocr_max_output_bytes
    ocr_max_pages = settings.dang_ocr_max_pages
    ocr_dpi = settings.dang_ocr_dpi
    max_image_pixels = settings.dang_ocr_max_image_pixels
    ocr_engine = settings.dang_ocr_engine.strip().lower()
    ocr_languages = settings.dang_ocr_languages.strip()
    if not ocr_languages:
        raise RuntimeError("DANG_OCR_LANGUAGES must not be empty")

    scanner = ClamAVScanner(
        host=clamav_host,
        port=scanner_port,
        timeout_seconds=scanner_timeout,
        max_scan_bytes=max_upload_bytes,
    )
    tokenizer = LocalTokenizerCodec(Path(tokenizer_path))
    language_detector = None
    if embedding_provider == "gemini":
        embeddings = GoogleGeminiEmbeddingProvider(
            api_key=gemini_api_key,
            model=settings.dang_gemini_embedding_model.strip(),
            dimensions=dimensions,
            max_concurrency=batch_size,
        )
        language_detector = GoogleGeminiLanguageDetector(
            api_key=gemini_api_key,
            model=settings.dang_gemini_language_model.strip(),
        )
    else:
        embeddings = build_embedding_provider(
            base_url=embedding_url,
            dimensions=dimensions,
            batch_size=batch_size,
            settings=settings,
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
        ocrmypdf_binary=settings.dang_ocrmypdf_bin.strip(),
        tesseract_binary=settings.dang_tesseract_bin.strip(),
        tesseract_dpi=ocr_dpi,
        max_image_pixels=max_image_pixels,
    )
    chunker = TokenAwareChunker(
        tokenizer=tokenizer,
        chunk_tokens=chunk_tokens,
        overlap_tokens=overlap_tokens,
    )
    ingestion = KnowledgeIngestionPipeline(
        extractor=extractor,
        chunker=chunker,
        embeddings=embeddings,
        repository=repository,
        embedding_dimensions=dimensions,
        malware_scanner=scanner,
        pdf_ocr=pdf_ocr,
        language_detector=language_detector,
    )
    reranker_url = settings.dang_reranker_base_url.strip()
    reranker = None
    if reranker_url:
        reranker = TEIReranker(
            base_url=reranker_url,
            api_key=settings.dang_reranker_api_key.get_secret_value() or None,
            allow_insecure_http=settings.dang_reranker_allow_insecure_http,
            batch_size=settings.dang_reranker_batch_size,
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
        worker_id=settings.dang_knowledge_worker_id.strip(),
        max_file_bytes=max_upload_bytes,
        lease_seconds=settings.dang_knowledge_worker_lease_seconds,
        heartbeat_interval_seconds=settings.dang_knowledge_worker_heartbeat_seconds,
        max_concurrency=settings.dang_knowledge_worker_concurrency,
    )
    return KnowledgeRuntime(
        repository=repository,
        ingestion=ingestion,
        search=search,
        queue=queue,
        worker=worker,
        max_upload_bytes=max_upload_bytes,
    )
