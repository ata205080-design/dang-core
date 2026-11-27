import pytest

from dang.core.runtime_factory import (
    build_agent_core_runtime,
    build_model_router_from_environment,
)
from dang.tools.adapters.n8n import N8nAdapter
from dang.tools.supabase_execution_persistence import SupabaseExecutionPersistence
from dang.tools.supabase_registry import SupabaseToolRegistry


class KnowledgeRuntimeFake:
    def __init__(self) -> None:
        self.search = object()


def configure_gemini(monkeypatch) -> None:
    monkeypatch.setenv("DANG_LLM_GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("DANG_LLM_GEMINI_MODEL", "gemini-test")
    monkeypatch.setenv("DANG_LLM_LANGUAGES", "fa,en,ar")


def test_model_router_factory_requires_explicit_language_configuration(monkeypatch) -> None:
    monkeypatch.setenv("DANG_LLM_GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("DANG_LLM_GEMINI_MODEL", "gemini-test")
    monkeypatch.delenv("DANG_LLM_LANGUAGES", raising=False)
    with pytest.raises(RuntimeError, match="DANG_LLM_LANGUAGES"):
        build_model_router_from_environment()


def test_model_router_factory_builds_gemini_provider_and_local_only_policy(monkeypatch) -> None:
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_LLM_OLLAMA_BASE_URL", "http://localhost:11434")
    monkeypatch.setenv("DANG_LLM_OLLAMA_MODEL", "qwen-test")
    monkeypatch.setenv("DANG_LLM_REQUIRE_LOCAL", "true")
    router, policy = build_model_router_from_environment()
    assert set(router._providers) == {"gemini", "ollama"}
    assert policy.require_local is True
    assert policy.allow_cloud is False


def test_agent_runtime_factory_requires_signed_n8n_webhook(monkeypatch) -> None:
    configure_gemini(monkeypatch)
    monkeypatch.delenv("DANG_N8N_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("DANG_N8N_SHARED_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="DANG_N8N_WEBHOOK_URL"):
        build_agent_core_runtime(
            supabase_client=object(),
            knowledge_runtime=KnowledgeRuntimeFake(),
        )


def test_agent_runtime_factory_rejects_insecure_n8n_webhook(monkeypatch) -> None:
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_N8N_WEBHOOK_URL", "http://n8n.example/webhook/dang")
    monkeypatch.setenv("DANG_N8N_SHARED_SECRET", "x" * 40)
    with pytest.raises(ValueError, match="HTTPS"):
        build_agent_core_runtime(
            supabase_client=object(),
            knowledge_runtime=KnowledgeRuntimeFake(),
        )


def test_agent_runtime_factory_injects_durable_n8n_execution_path(monkeypatch) -> None:
    configure_gemini(monkeypatch)
    monkeypatch.setenv(
        "DANG_N8N_WEBHOOK_URL", "https://n8n.example/webhook/dang-tool-execute"
    )
    monkeypatch.setenv("DANG_N8N_SHARED_SECRET", "x" * 40)

    runtime = build_agent_core_runtime(
        supabase_client=object(),
        knowledge_runtime=KnowledgeRuntimeFake(),
    )

    assert isinstance(runtime._tool_registry, SupabaseToolRegistry)
    assert isinstance(runtime._dispatcher._executor, N8nAdapter)
    assert isinstance(
        runtime._dispatcher._execution_persistence,
        SupabaseExecutionPersistence,
    )
    assert runtime._dispatcher._executor._url.endswith("/webhook/dang-tool-execute")
