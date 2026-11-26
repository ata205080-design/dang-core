import pytest

from dang.core.runtime_factory import (
    build_agent_core_runtime,
    build_model_router_from_environment,
)


class KnowledgeRuntimeFake:
    def __init__(self):
        self.search = object()


def configure_gemini(monkeypatch):
    monkeypatch.setenv("DANG_LLM_GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("DANG_LLM_GEMINI_MODEL", "gemini-test")
    monkeypatch.setenv("DANG_LLM_LANGUAGES", "fa,en,ar")


def test_model_router_factory_requires_explicit_language_configuration(monkeypatch):
    monkeypatch.setenv("DANG_LLM_GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("DANG_LLM_GEMINI_MODEL", "gemini-test")
    monkeypatch.delenv("DANG_LLM_LANGUAGES", raising=False)
    with pytest.raises(RuntimeError, match="DANG_LLM_LANGUAGES"):
        build_model_router_from_environment()


def test_model_router_factory_builds_gemini_provider_and_local_only_policy(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_LLM_OLLAMA_BASE_URL", "http://localhost:11434")
    monkeypatch.setenv("DANG_LLM_OLLAMA_MODEL", "qwen-test")
    monkeypatch.setenv("DANG_LLM_REQUIRE_LOCAL", "true")
    router, policy = build_model_router_from_environment()
    assert set(router._providers) == {"gemini", "ollama"}
    assert policy.require_local is True
    assert policy.allow_cloud is False


def test_agent_runtime_factory_requires_signed_n8n_webhook(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.delenv("DANG_N8N_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("DANG_N8N_SHARED_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="DANG_N8N_WEBHOOK_URL"):
        build_agent_core_runtime(
            supabase_client=object(),
            knowledge_runtime=KnowledgeRuntimeFake(),
        )


def test_agent_runtime_factory_composes_core_without_network_calls(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv(
        "DANG_N8N_WEBHOOK_URL",
        "https://n8n.example.com/webhook/dang-agent",
    )
    monkeypatch.setenv("DANG_N8N_SHARED_SECRET", "x" * 40)
    runtime = build_agent_core_runtime(
        supabase_client=object(),
        knowledge_runtime=KnowledgeRuntimeFake(),
    )
    assert runtime._knowledge_search is not None
    assert runtime._planner is not None
    assert runtime._guardrails is not None
    assert runtime._dispatcher is not None
    assert runtime._responder is not None
