from __future__ import annotations

import pytest

from dang.core.runtime_factory import build_model_router_from_environment
from dang.providers.contracts import ChatMessage, GenerationRequest


def configure_gemini(monkeypatch, models: str) -> None:
    monkeypatch.setenv("DANG_LLM_LANGUAGES", "en,fa,ar,de")
    monkeypatch.setenv("DANG_LLM_GEMINI_API_KEY", "test-api-key-not-a-real-secret")
    monkeypatch.setenv("DANG_LLM_GEMINI_MODELS", models)
    monkeypatch.delenv("DANG_LLM_GEMINI_MODEL", raising=False)
    monkeypatch.setenv("DANG_LLM_PREFERRED_PROVIDERS", "gemini")


def test_multiple_gemini_models_are_registered_as_independent_router_candidates(monkeypatch):
    configure_gemini(monkeypatch, "gemini-3.8-flash,gemini-3.7-flash")

    router, policy = build_model_router_from_environment()
    request = GenerationRequest(
        messages=(ChatMessage(role="user", content="سلام"),),
        task="response",
        language="fa",
    )

    candidates = router.eligible_provider_ids(request=request, policy=policy)

    assert candidates == ("gemini:gemini-3.8-flash", "gemini:gemini-3.7-flash")
    assert router._providers[candidates[0]].capabilities.model_id == "gemini-3.8-flash"
    assert router._providers[candidates[1]].capabilities.model_id == "gemini-3.7-flash"


def test_single_legacy_gemini_model_setting_remains_compatible(monkeypatch):
    monkeypatch.setenv("DANG_LLM_LANGUAGES", "en,fa")
    monkeypatch.setenv("DANG_LLM_GEMINI_API_KEY", "test-api-key-not-a-real-secret")
    monkeypatch.setenv("DANG_LLM_GEMINI_MODEL", "gemini-3.8-flash")
    monkeypatch.delenv("DANG_LLM_GEMINI_MODELS", raising=False)

    router, policy = build_model_router_from_environment()
    request = GenerationRequest(
        messages=(ChatMessage(role="user", content="Hello"),),
        task="response",
        language="en",
    )

    assert router.eligible_provider_ids(request=request, policy=policy) == ("gemini",)


def test_multiple_gemini_model_configuration_rejects_duplicates_and_bad_ids(monkeypatch):
    configure_gemini(monkeypatch, "gemini-3.8-flash,gemini-3.8-flash")
    with pytest.raises(RuntimeError, match="unique model IDs"):
        build_model_router_from_environment()

    configure_gemini(monkeypatch, "not-a-gemini-model")
    with pytest.raises(RuntimeError, match="invalid Gemini model ID"):
        build_model_router_from_environment()
