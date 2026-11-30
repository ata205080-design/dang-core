from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


ModelTask = Literal[
    "generate_content",
    "embeddings",
    "speech_to_text",
    "text_to_speech",
    "audio_understanding",
    "language_detection",
    "live_audio",
    "image_understanding",
    "video_understanding",
    "count_tokens",
]


@dataclass(frozen=True)
class ModelExecutionRoute:
    model_id: str
    surface: str
    task: ModelTask
    adapter_id: str
    lifecycle_status: str = "unspecified"

    def __post_init__(self) -> None:
        if not self.model_id.strip() or not self.adapter_id.strip():
            raise ValueError("Model and adapter IDs are required")
        if self.lifecycle_status not in {"ga", "preview", "unspecified"}:
            raise ValueError(
                "Retired or unknown lifecycle states cannot be registered for execution"
            )


class ModelNotExecutableError(LookupError):
    """No task-specific, explicitly registered adapter exists for this model."""


class ModelExecutionRegistry:
    """Fail-closed registry: discovery alone never makes a model executable."""

    def __init__(self) -> None:
        self._routes: dict[tuple[str, str, str], ModelExecutionRoute] = {}

    def register(self, route: ModelExecutionRoute) -> None:
        key = (route.surface, route.model_id, route.task)
        if key in self._routes:
            raise ValueError("A model execution route is already registered")
        self._routes[key] = route

    def resolve(
        self,
        *,
        surface: str,
        model_id: str,
        task: ModelTask,
    ) -> ModelExecutionRoute:
        route = self._routes.get((surface, model_id, task))
        if route is None:
            raise ModelNotExecutableError(
                "No explicitly registered adapter supports this model and task"
            )
        return route

    def routes(self) -> tuple[ModelExecutionRoute, ...]:
        return tuple(
            self._routes[key]
            for key in sorted(self._routes)
        )

    def capabilities_for(self, *, surface: str, model_id: str) -> list[str]:
        return sorted(
            route.task
            for route in self._routes.values()
            if route.surface == surface and route.model_id == model_id
        )



def lifecycle_allows_execution(
    lifecycle_status: str,
    *,
    allow_preview: bool = False,
) -> bool:
    """Fail closed for retired models and require explicit opt-in for preview models."""
    normalized = lifecycle_status.strip().lower()
    if any(
        marker in normalized
        for marker in ("retired", "deprecated", "discontinued", "end_of_life")
    ):
        return False
    if not allow_preview and any(
        marker in normalized
        for marker in ("preview", "experimental", "alpha", "beta")
    ):
        return False
    return True
