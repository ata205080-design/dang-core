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



def model_supports_text_generation(model: dict) -> bool:
    """Conservatively identify models suitable for the text-only LLM adapter."""
    methods = model.get("supportedGenerationMethods")
    if not isinstance(methods, list) or "generateContent" not in methods:
        return False

    output_types = model.get("supportedOutputTypes")
    if isinstance(output_types, list) and output_types:
        if not any(
            isinstance(value, str) and "text" in value.lower()
            for value in output_types
        ):
            return False

    name = str(model.get("name", "")).rsplit("/", 1)[-1].lower()
    descriptive_text = " ".join(
        str(model.get(field, ""))
        for field in ("displayName", "description")
    ).lower()
    specialist_name_markers = (
        "embedding",
        "-tts",
        "-transcribe",
        "-live",
        "native-audio",
        "audio-generation",
        "-image",
        "-video",
    )
    specialist_description_markers = (
        "text-to-speech",
        "speech synthesis",
        "transcription model",
        "embedding model",
        "image generation",
        "video generation",
        "audio generation",
    )
    if any(marker in name for marker in specialist_name_markers):
        return False
    if any(marker in descriptive_text for marker in specialist_description_markers):
        return False
    return True
