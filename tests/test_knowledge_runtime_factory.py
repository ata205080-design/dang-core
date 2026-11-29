import pytest

from dang.knowledge.ocr import ImageOCRDocumentTextExtractor
from dang.knowledge.runtime_factory import (
    _integer_setting,
    build_knowledge_runtime,
    build_pdf_ocr_components,
)


def test_runtime_rejects_embedding_dimensions_incompatible_with_supabase_schema(monkeypatch):
    monkeypatch.setenv("DANG_TOKENIZER_JSON", "/tmp/tokenizer.json")
    monkeypatch.setenv("DANG_CLAMAV_HOST", "clamav")
    monkeypatch.setenv("DANG_EMBEDDING_DIMENSIONS", "768")

    with pytest.raises(RuntimeError, match="requires exactly 1024 embedding dimensions"):
        build_knowledge_runtime(supabase_client=object())



def test_runtime_requires_google_gemini_key_after_schema_compatibility_checks(monkeypatch):
    monkeypatch.setenv("DANG_TOKENIZER_JSON", "/tmp/tokenizer.json")
    monkeypatch.setenv("DANG_CLAMAV_HOST", "clamav")
    monkeypatch.setenv("DANG_EMBEDDING_DIMENSIONS", "1024")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        build_knowledge_runtime(supabase_client=object())



def test_runtime_requires_explicit_installed_ocr_language_packs(monkeypatch):
    monkeypatch.setenv("DANG_TOKENIZER_JSON", "/tmp/tokenizer.json")
    monkeypatch.setenv("DANG_CLAMAV_HOST", "clamav")
    monkeypatch.setenv("DANG_EMBEDDING_DIMENSIONS", "1024")
    monkeypatch.setenv("GEMINI_API_KEY", "test-google-key")
    monkeypatch.delenv("DANG_OCR_LANGUAGES", raising=False)

    with pytest.raises(RuntimeError, match="DANG_OCR_LANGUAGES must not be empty"):
        build_knowledge_runtime(supabase_client=object())



@pytest.mark.parametrize("engine", ["ocrmypdf", "tesseract"])
def test_pdf_ocr_runtime_also_enables_bounded_jpeg_png_ocr(engine):
    extractor, processor = build_pdf_ocr_components(
        engine=engine,
        languages="eng+fas+ara",
        timeout_seconds=120,
        max_input_bytes=10 * 1024 * 1024,
        max_output_bytes=20 * 1024 * 1024,
        max_pages=50,
        max_expanded_bytes=50 * 1024 * 1024,
    )

    assert isinstance(extractor, ImageOCRDocumentTextExtractor)
    assert (processor is not None) is (engine == "ocrmypdf")



def test_runtime_rejects_worker_concurrency_above_safe_per_process_cap(monkeypatch):
    monkeypatch.setenv("DANG_KNOWLEDGE_WORKER_CONCURRENCY", "5")

    with pytest.raises(RuntimeError, match="between 1 and 4"):
        _integer_setting(
            "DANG_KNOWLEDGE_WORKER_CONCURRENCY",
            4,
            minimum=1,
            maximum=4,
        )



def test_runtime_bounds_document_extraction_concurrency(monkeypatch):
    monkeypatch.delenv("DANG_KNOWLEDGE_MAX_CONCURRENT_EXTRACTIONS", raising=False)
    assert _integer_setting(
        "DANG_KNOWLEDGE_MAX_CONCURRENT_EXTRACTIONS", 2, minimum=1, maximum=4
    ) == 2

    monkeypatch.setenv("DANG_KNOWLEDGE_MAX_CONCURRENT_EXTRACTIONS", "4")
    assert _integer_setting(
        "DANG_KNOWLEDGE_MAX_CONCURRENT_EXTRACTIONS", 2, minimum=1, maximum=4
    ) == 4

    monkeypatch.setenv("DANG_KNOWLEDGE_MAX_CONCURRENT_EXTRACTIONS", "5")
    with pytest.raises(RuntimeError, match="between 1 and 4"):
        _integer_setting(
            "DANG_KNOWLEDGE_MAX_CONCURRENT_EXTRACTIONS", 2, minimum=1, maximum=4
        )
