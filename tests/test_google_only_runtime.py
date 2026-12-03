from __future__ import annotations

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


def _configure_gemini(monkeypatch) -> None:
    monkeypatch.setenv("DANG_LLM_LANGUAGES", "fa,en,ar")
    monkeypatch.setenv("DANG_LLM_GEMINI_API_KEY", "test-google-key")
    monkeypatch.setenv("DANG_LLM_GEMINI_MODEL", "gemini-3.8-flash")
    monkeypatch.delenv("DANG_LLM_GEMINI_MODELS", raising=False)
    monkeypatch.setenv("DANG_LLM_ALLOWED_PROVIDERS", "gemini")
    monkeypatch.setenv("DANG_LLM_PREFERRED_PROVIDERS", "gemini")
    monkeypatch.delenv("DANG_LLM_OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("DANG_LLM_OPENAI_MODEL", raising=False)
    monkeypatch.delenv("DANG_LLM_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("DANG_LLM_OLLAMA_BASE_URL", raising=False)
    monkeypatch.delenv("DANG_LLM_OLLAMA_MODEL", raising=False)
    monkeypatch.setenv("DANG_LLM_ALLOW_CLOUD", "true")
    monkeypatch.setenv("DANG_LLM_REQUIRE_LOCAL", "false")


def test_agent_runtime_uses_only_the_allowed_gemini_provider(monkeypatch):
    _configure_gemini(monkeypatch)

    router, policy = build_model_router_from_environment()

    assert policy.allowed_provider_ids == frozenset({"gemini"})
    assert router.eligible_provider_ids(request=_request("fa"), policy=policy) == ("gemini",)
    assert router.eligible_provider_ids(request=_request("en"), policy=policy) == ("gemini",)
    assert router.eligible_provider_ids(request=_request("ar"), policy=policy) == ("gemini",)
    # Gemini must not be restricted to the optional non-Gemini provider allowlist.
    assert router.eligible_provider_ids(request=_request("de"), policy=policy) == ("gemini",)
    assert router.eligible_provider_ids(request=_request("ja-JP"), policy=policy) == ("gemini",)


def test_gemini_only_runtime_does_not_require_language_allowlist(monkeypatch):
    _configure_gemini(monkeypatch)
    monkeypatch.delenv("DANG_LLM_LANGUAGES", raising=False)

    router, policy = build_model_router_from_environment()

    assert router.eligible_provider_ids(request=_request("zh-Hans"), policy=policy) == ("gemini",)


def test_agent_runtime_requires_google_key(monkeypatch):
    monkeypatch.setenv("DANG_LLM_LANGUAGES", "fa,en,ar")
    monkeypatch.delenv("DANG_LLM_GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("DANG_LLM_GEMINI_MODEL", "gemini-3.8-flash")
    monkeypatch.delenv("DANG_LLM_GEMINI_MODELS", raising=False)
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        build_model_router_from_environment()


def test_agent_runtime_rejects_local_only_policy_without_local_provider(monkeypatch):
    _configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_LLM_REQUIRE_LOCAL", "true")
    with pytest.raises(RuntimeError, match="Local-only model policy"):
        build_model_router_from_environment()
