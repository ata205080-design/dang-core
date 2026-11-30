from __future__ import annotations

import pytest

from dang.models.execution import (
    ModelExecutionRegistry,
    ModelExecutionRoute,
    ModelNotExecutableError,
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
