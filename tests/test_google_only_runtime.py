import pytest

from dang.core.runtime_factory import build_model_router_from_environment
from dang.providers.contracts import ChatMessage, GenerationRequest


def _request(language: str) -> GenerationRequest:
    return GenerationRequest(
        messages=(ChatMessage("user", "Hello"),),
        task="planning",
        language=language,
        max_output_tokens=1024,
    )


def test_agent_runtime_uses_google_only_and_accepts_open_vocabulary_languages(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-google-key")
    monkeypatch.delenv("DANG_LLM_GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("DANG_LLM_GEMINI_MODEL", "gemini-3.1-flash-lite")
    monkeypatch.delenv("DANG_LLM_LANGUAGES", raising=False)
    monkeypatch.delenv("DANG_LLM_OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("DANG_LLM_OPENAI_MODEL", raising=False)
    monkeypatch.delenv("DANG_LLM_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("DANG_LLM_OLLAMA_BASE_URL", raising=False)
    monkeypatch.delenv("DANG_LLM_OLLAMA_MODEL", raising=False)
    monkeypatch.setenv("DANG_LLM_ALLOW_CLOUD", "true")
    monkeypatch.setenv("DANG_LLM_REQUIRE_LOCAL", "false")

    router, policy = build_model_router_from_environment()

    assert policy.allowed_provider_ids == frozenset({"gemini"})
    assert policy.allow_fallback is False
    assert router.eligible_provider_ids(request=_request("ja"), policy=policy) == ("gemini",)
    assert router.eligible_provider_ids(request=_request("zh-Hant"), policy=policy) == ("gemini",)
    assert router.eligible_provider_ids(request=_request("und"), policy=policy) == ("gemini",)


def test_agent_runtime_requires_google_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("DANG_LLM_GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("DANG_LLM_GEMINI_MODEL", "gemini-3.1-flash-lite")
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        build_model_router_from_environment()


def test_agent_runtime_rejects_local_only_policy_when_only_google_cloud_is_enabled(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-google-key")
    monkeypatch.setenv("DANG_LLM_GEMINI_MODEL", "gemini-3.1-flash-lite")
    monkeypatch.setenv("DANG_LLM_REQUIRE_LOCAL", "true")
    with pytest.raises(RuntimeError, match="Google Gemini cloud-only"):
        build_model_router_from_environment()
