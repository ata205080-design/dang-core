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
    from dang.core.config import get_settings

    monkeypatch.setenv("DANG_RERANKER_ALLOW_INSECURE_HTTP", "yes")
    with pytest.raises(ValueError, match="exactly true or false"):
        get_settings()


def test_runtime_boolean_settings_accept_only_explicit_true_or_false(monkeypatch):
    from dang.core.config import get_settings

    monkeypatch.setenv("DANG_RERANKER_ALLOW_INSECURE_HTTP", "TRUE")
    assert get_settings().dang_reranker_allow_insecure_http is True
    monkeypatch.setenv("DANG_RERANKER_ALLOW_INSECURE_HTTP", "false")
    assert get_settings().dang_reranker_allow_insecure_http is False


def test_knowledge_runtime_settings_snapshot_contains_bounded_ingestion_policy(monkeypatch):
    from dang.core.config import get_settings

    monkeypatch.setenv("DANG_EMBEDDING_PROVIDER", "tei")
    monkeypatch.setenv("DANG_EMBEDDING_BASE_URL", "https://embeddings.example")
    monkeypatch.setenv("DANG_TOKENIZER_JSON", "/tmp/tokenizer.json")
    monkeypatch.setenv("DANG_CLAMAV_HOST", "clamav")
    monkeypatch.setenv("DANG_EMBEDDING_BATCH_SIZE", "24")
    monkeypatch.setenv("DANG_CHUNK_TOKENS", "900")
    monkeypatch.setenv("DANG_CHUNK_OVERLAP_TOKENS", "100")
    monkeypatch.setenv("DANG_KNOWLEDGE_WORKER_CONCURRENCY", "2")

    settings = get_settings()

    assert settings.dang_embedding_provider == "tei"
    assert settings.dang_embedding_batch_size == 24
    assert settings.dang_chunk_tokens == 900
    assert settings.dang_chunk_overlap_tokens == 100
    assert settings.dang_knowledge_worker_concurrency == 2


def test_knowledge_runtime_settings_reject_invalid_ingestion_bounds(monkeypatch):
    from dang.core.config import get_settings

    monkeypatch.setenv("DANG_KNOWLEDGE_MAX_UPLOAD_BYTES", "100")
    with pytest.raises(ValueError, match="DANG_KNOWLEDGE_MAX_UPLOAD_BYTES"):
        get_settings()


def test_knowledge_runtime_settings_reject_invalid_worker_timeouts(monkeypatch):
    from dang.core.config import get_settings

    monkeypatch.setenv("DANG_KNOWLEDGE_WORKER_HEARTBEAT_SECONDS", "0.5")
    with pytest.raises(ValueError, match="DANG_KNOWLEDGE_WORKER_HEARTBEAT_SECONDS"):
        get_settings()
