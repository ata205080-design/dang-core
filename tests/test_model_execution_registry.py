from __future__ import annotations

import pytest

from dang.models.execution import (
    ModelExecutionRegistry,
    ModelExecutionRoute,
    ModelNotExecutableError,
    lifecycle_allows_execution,
)


def test_registry_resolves_only_exact_model_surface_and_task_routes():
    registry = ModelExecutionRegistry()
    route = ModelExecutionRoute(
        model_id="gemini-3.8-live",
        surface="agent_platform_model_garden",
        task="live_audio",
        adapter_id="google-gemini-live",
    )
    registry.register(route)

    assert registry.resolve(
        surface="agent_platform_model_garden",
        model_id="gemini-3.8-live",
        task="live_audio",
    ) == route
    assert registry.capabilities_for(
        surface="agent_platform_model_garden",
        model_id="gemini-3.8-live",
    ) == ["live_audio"]


def test_registry_fails_closed_for_wrong_surface_or_unsupported_task():
    registry = ModelExecutionRegistry()
    registry.register(
        ModelExecutionRoute(
            model_id="gemini-3.8-live",
            surface="agent_platform_model_garden",
            task="live_audio",
            adapter_id="google-gemini-live",
        )
    )

    with pytest.raises(ModelNotExecutableError):
        registry.resolve(
            surface="gemini_developer_api",
            model_id="gemini-3.8-live",
            task="live_audio",
        )
    with pytest.raises(ModelNotExecutableError):
        registry.resolve(
            surface="agent_platform_model_garden",
            model_id="gemini-3.8-live",
            task="generate_content",
        )


def test_registry_rejects_duplicate_routes_and_retired_models():
    registry = ModelExecutionRegistry()
    route = ModelExecutionRoute(
        model_id="gemini-3.8-live",
        surface="agent_platform_model_garden",
        task="live_audio",
        adapter_id="google-gemini-live",
    )
    registry.register(route)
    with pytest.raises(ValueError, match="already registered"):
        registry.register(route)
    with pytest.raises(ValueError, match="Retired"):
        ModelExecutionRoute(
            model_id="gemini-old",
            surface="agent_platform_model_garden",
            task="live_audio",
            adapter_id="retired-adapter",
            lifecycle_status="retired",
        )



def test_model_lifecycle_policy_blocks_retired_and_requires_preview_opt_in():
    assert lifecycle_allows_execution("ga") is True
    assert lifecycle_allows_execution("unspecified") is True
    assert lifecycle_allows_execution("retired") is False
    assert lifecycle_allows_execution("deprecated") is False
    assert lifecycle_allows_execution("public_preview") is False
    assert lifecycle_allows_execution("experimental", allow_preview=True) is True



def test_text_generation_capability_excludes_audio_only_and_specialist_models():
    from dang.models.execution import model_supports_text_generation

    assert model_supports_text_generation(
        {
            "name": "models/gemini-3.8-flash",
            "supportedGenerationMethods": ["generateContent"],
            "supportedOutputTypes": ["text"],
        }
    )
    assert not model_supports_text_generation(
        {
            "name": "models/gemini-3.8-flash-tts",
            "supportedGenerationMethods": ["generateContent"],
        }
    )
    assert not model_supports_text_generation(
        {
            "name": "models/gemini-audio-output",
            "supportedGenerationMethods": ["generateContent"],
            "supportedOutputTypes": ["audio"],
        }
    )
