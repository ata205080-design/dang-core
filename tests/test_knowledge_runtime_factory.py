import pytest

from dang.knowledge.runtime_factory import build_knowledge_runtime


def test_runtime_rejects_embedding_dimensions_incompatible_with_supabase_schema(monkeypatch):
    monkeypatch.setenv("DANG_EMBEDDING_PROVIDER", "tei")
    monkeypatch.setenv("DANG_EMBEDDING_BASE_URL", "https://embeddings.example")
    monkeypatch.setenv("DANG_TOKENIZER_JSON", "/tmp/tokenizer.json")
    monkeypatch.setenv("DANG_CLAMAV_HOST", "clamav")
    monkeypatch.setenv("DANG_EMBEDDING_DIMENSIONS", "768")

    with pytest.raises(RuntimeError, match="requires exactly 1024 embedding dimensions"):
        build_knowledge_runtime(supabase_client=object())



def test_runtime_boolean_settings_reject_ambiguous_values(monkeypatch):
    from dang.knowledge.runtime_factory import _boolean_setting

    monkeypatch.setenv("DANG_RERANKER_ALLOW_INSECURE_HTTP", "yes")
    with pytest.raises(RuntimeError, match="must be true or false"):
        _boolean_setting("DANG_RERANKER_ALLOW_INSECURE_HTTP")


def test_runtime_boolean_settings_accept_only_explicit_true_or_false(monkeypatch):
    from dang.knowledge.runtime_factory import _boolean_setting

    monkeypatch.setenv("DANG_RERANKER_ALLOW_INSECURE_HTTP", "TRUE")
    assert _boolean_setting("DANG_RERANKER_ALLOW_INSECURE_HTTP") is True
    monkeypatch.setenv("DANG_RERANKER_ALLOW_INSECURE_HTTP", "false")
    assert _boolean_setting("DANG_RERANKER_ALLOW_INSECURE_HTTP") is False
