import pytest

from dang.knowledge.runtime_factory import build_knowledge_runtime


def test_runtime_rejects_embedding_dimensions_incompatible_with_supabase_schema(monkeypatch):
    monkeypatch.setenv("DANG_EMBEDDING_BASE_URL", "https://embeddings.example")
    monkeypatch.setenv("DANG_TOKENIZER_JSON", "/tmp/tokenizer.json")
    monkeypatch.setenv("DANG_CLAMAV_HOST", "clamav")
    monkeypatch.setenv("DANG_EMBEDDING_DIMENSIONS", "768")

    with pytest.raises(RuntimeError, match="requires exactly 1024 embedding dimensions"):
        build_knowledge_runtime(supabase_client=object())
