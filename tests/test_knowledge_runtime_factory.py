import pytest

from dang.knowledge.runtime_factory import build_knowledge_runtime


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



def test_runtime_requires_explicit_ocr_language_configuration(monkeypatch):
    monkeypatch.setenv("DANG_TOKENIZER_JSON", "/tmp/tokenizer.json")
    monkeypatch.setenv("DANG_CLAMAV_HOST", "clamav")
    monkeypatch.setenv("DANG_EMBEDDING_DIMENSIONS", "1024")
    monkeypatch.setenv("GEMINI_API_KEY", "test-google-key")
    monkeypatch.delenv("DANG_OCR_LANGUAGES", raising=False)

    with pytest.raises(RuntimeError, match="DANG_OCR_LANGUAGES must not be empty"):
        build_knowledge_runtime(supabase_client=object())


def test_runtime_wires_optional_reranker_and_image_ocr(monkeypatch):
    from dang.knowledge import runtime_factory

    monkeypatch.setenv("DANG_TOKENIZER_JSON", "/tmp/tokenizer.json")
    monkeypatch.setenv("DANG_CLAMAV_HOST", "clamav")
    monkeypatch.setenv("GEMINI_API_KEY", "test-google-key")
    monkeypatch.setenv("DANG_OCR_LANGUAGES", "eng+fas+ara")
    monkeypatch.setenv("DANG_RERANKER_URL", "https://reranker.internal")
    monkeypatch.setenv("DANG_RERANKER_API_KEY", "test-reranker-key")
    monkeypatch.delenv("DANG_RERANKER_ALLOW_INSECURE_HTTP", raising=False)

    class FakeComponent:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class FakeTokenizer:
        def __init__(self, path):
            self.path = path

        def encode(self, text):
            return list(text)

        def decode(self, tokens):
            return "".join(tokens)

    class FakeRepository:
        pass

    class FakeQueue:
        pass

    class FakeWorker:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    monkeypatch.setattr(runtime_factory, "validate_tesseract_languages", lambda binary, languages: tuple(languages.split("+")))
    monkeypatch.setattr(runtime_factory, "ClamAVScanner", lambda **kwargs: object())
    monkeypatch.setattr(runtime_factory, "LocalTokenizerCodec", FakeTokenizer)
    monkeypatch.setattr(runtime_factory, "GoogleGeminiEmbeddingProvider", FakeComponent)
    monkeypatch.setattr(runtime_factory, "GoogleGeminiLanguageDetector", FakeComponent)
    monkeypatch.setattr(runtime_factory, "SupabaseKnowledgeRepository", lambda client: FakeRepository())
    monkeypatch.setattr(runtime_factory, "OCRmyPDFProcessor", FakeComponent)
    monkeypatch.setattr(runtime_factory, "TesseractImageOCRProvider", FakeComponent)
    monkeypatch.setattr(runtime_factory, "TEIReranker", FakeComponent)
    monkeypatch.setattr(runtime_factory, "SupabaseKnowledgeIngestionQueue", lambda client: FakeQueue())
    monkeypatch.setattr(runtime_factory, "KnowledgeIngestionWorker", FakeWorker)

    runtime = runtime_factory.build_knowledge_runtime(supabase_client=object())

    assert runtime.search._reranker.kwargs["base_url"] == "https://reranker.internal"
    assert runtime.search._reranker.kwargs["api_key"] == "test-reranker-key"
    assert runtime.ingestion._image_ocr.kwargs["languages"] == "eng+fas+ara"
    assert runtime.ingestion._image_ocr.kwargs["max_input_bytes"] == 25 * 1024 * 1024
    assert runtime.ingestion._pdf_ocr.kwargs["max_pages"] == 100
    assert runtime.ingestion._pdf_ocr.kwargs["timeout_seconds"] == 300
    assert runtime.worker.kwargs["max_file_bytes"] == 25 * 1024 * 1024



def test_runtime_requires_malware_scanner_host_before_enabling_ingestion(monkeypatch):
    monkeypatch.setenv("DANG_TOKENIZER_JSON", "/tmp/tokenizer.json")
    monkeypatch.delenv("DANG_CLAMAV_HOST", raising=False)

    with pytest.raises(RuntimeError, match="DANG_CLAMAV_HOST"):
        build_knowledge_runtime(supabase_client=object())
