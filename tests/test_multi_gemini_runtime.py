from __future__ import annotations

from typing import ClassVar

import pytest

from dang.core.runtime_factory import build_model_router_from_environment
from dang.providers.contracts import ChatMessage, GenerationRequest


def configure_gemini(monkeypatch, models: str) -> None:
    monkeypatch.setenv("DANG_LLM_LANGUAGES", "en,fa,ar,de")
    monkeypatch.setenv("DANG_LLM_GEMINI_API_KEY", "test-api-key-not-a-real-secret")
    monkeypatch.setenv("DANG_LLM_GEMINI_MODELS", models)
    monkeypatch.delenv("DANG_LLM_GEMINI_MODEL", raising=False)
    monkeypatch.setenv("DANG_LLM_PREFERRED_PROVIDERS", "gemini")
    monkeypatch.setenv("DANG_LLM_GEMINI_PREVIEW_MODELS_ENABLED", "false")
    monkeypatch.setenv("DANG_LLM_ALLOW_CLOUD", "true")
    monkeypatch.setenv("DANG_LLM_REQUIRE_LOCAL", "false")
    for name in (
        "DANG_LLM_OPENAI_BASE_URL",
        "DANG_LLM_OPENAI_MODEL",
        "DANG_LLM_OPENAI_API_KEY",
        "DANG_LLM_OLLAMA_BASE_URL",
        "DANG_LLM_OLLAMA_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)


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



class DiscoveryResponseFake:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class DiscoveryClientFake:
    payload: ClassVar[dict] = {}

    def __init__(self, **kwargs):
        self.params_seen = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return None

    def get(self, url, *, params, headers):
        assert url == "https://generativelanguage.googleapis.com/v1beta/models"
        assert headers["x-goog-api-key"] == "test-api-key-not-a-real-secret"
        self.params_seen.append(params)
        return DiscoveryResponseFake(self.payload)


def test_all_selector_discovers_every_accessible_generate_content_gemini_model(monkeypatch):
    configure_gemini(monkeypatch, "all")
    monkeypatch.setattr(
        "dang.core.runtime_factory.httpx.Client",
        DiscoveryClientFake,
    )
    DiscoveryClientFake.payload = {
        "models": [
            {
                "name": "models/gemini-4-flash",
                "supportedGenerationMethods": ["generateContent"],
            },
            {
                "name": "models/gemini-4-pro",
                "supportedGenerationMethods": ["generateContent"],
            },
            {
                "name": "models/gemini-4-embedding",
                "supportedGenerationMethods": ["embedContent"],
            },
            {
                "name": "models/gemini-4-flash-tts",
                "supportedGenerationMethods": ["generateContent"],
            },
            {
                "name": "models/gemini-4-live",
                "supportedGenerationMethods": ["generateContent"],
            },
            {
                "name": "models/gemini-4-preview",
                "displayName": "Gemini 4 Preview",
                "supportedGenerationMethods": ["generateContent"],
            },
            {
                "name": "models/gemini-old",
                "lifecycleStatus": "RETIRED",
                "supportedGenerationMethods": ["generateContent"],
            },
            {
                "name": "models/gemma-4",
                "supportedGenerationMethods": ["generateContent"],
            },
        ]
    }

    router, policy = build_model_router_from_environment()
    request = GenerationRequest(
        messages=(ChatMessage(role="user", content="Hello"),),
        task="response",
        language="en",
    )

    assert router.eligible_provider_ids(request=request, policy=policy) == (
        "gemini:gemini-4-flash",
        "gemini:gemini-4-pro",
    )


def test_all_selector_can_include_preview_models_only_with_explicit_opt_in(monkeypatch):
    configure_gemini(monkeypatch, "all")
    monkeypatch.setenv("DANG_LLM_GEMINI_PREVIEW_MODELS_ENABLED", "true")
    monkeypatch.setattr(
        "dang.core.runtime_factory.httpx.Client",
        DiscoveryClientFake,
    )
    DiscoveryClientFake.payload = {
        "models": [
            {
                "name": "models/gemini-4-flash",
                "supportedGenerationMethods": ["generateContent"],
            },
            {
                "name": "models/gemini-4-preview",
                "displayName": "Gemini 4 Preview",
                "supportedGenerationMethods": ["generateContent"],
            },
        ]
    }

    router, policy = build_model_router_from_environment()
    request = GenerationRequest(
        messages=(ChatMessage(role="user", content="Hello"),),
        task="response",
        language="en",
    )

    assert router.eligible_provider_ids(request=request, policy=policy) == (
        "gemini:gemini-4-flash",
        "gemini:gemini-4-preview",
    )


def test_all_selector_cannot_be_mixed_with_explicit_model_ids(monkeypatch):
    configure_gemini(monkeypatch, "all,gemini-4-flash")
    with pytest.raises(RuntimeError, match="cannot be combined"):
        build_model_router_from_environment()
