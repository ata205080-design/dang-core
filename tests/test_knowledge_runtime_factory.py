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



def test_runtime_requires_explicit_installed_ocr_language_packs(monkeypatch):
    monkeypatch.setenv("DANG_TOKENIZER_JSON", "/tmp/tokenizer.json")
    monkeypatch.setenv("DANG_CLAMAV_HOST", "clamav")
    monkeypatch.setenv("DANG_EMBEDDING_DIMENSIONS", "1024")
    monkeypatch.setenv("GEMINI_API_KEY", "test-google-key")
    monkeypatch.delenv("DANG_OCR_LANGUAGES", raising=False)

    with pytest.raises(RuntimeError, match="DANG_OCR_LANGUAGES must not be empty"):
        build_knowledge_runtime(supabase_client=object())
