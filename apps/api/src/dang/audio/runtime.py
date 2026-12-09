"""Opt-in server configuration; never install provider keys in an Android build."""
from __future__ import annotations

import os
from dataclasses import dataclass

from dang.audio.contracts import SpeechToTextProvider, TextToSpeechProvider
from dang.audio.google import (
    GoogleADCAuthTokenSource,
    GoogleGemini35Transcribe,
    GoogleGeminiEnterpriseTTS,
)


@dataclass(frozen=True, slots=True)
class StaffVoiceRuntime:
    stt: SpeechToTextProvider
    tts: TextToSpeechProvider | None = None
    tts_model_id: str = "gemini-3.8-flash-lite-tts"
    voice_name: str = "Kore"

    async def close(self) -> None:
        provider_ids: set[int] = set()
        for provider in (self.stt, self.tts):
            if provider is not None and id(provider) not in provider_ids:
                provider_ids.add(id(provider))
                close = getattr(provider, "close", None)
                if close is not None:
                    await close()


def configured_staff_voice() -> StaffVoiceRuntime | None:
    raw = os.getenv("DANG_STAFF_VOICE_ENABLED", "false").strip().lower()
    if raw not in {"true", "false"}:
        raise RuntimeError("DANG_STAFF_VOICE_ENABLED must be true or false")
    if raw == "false":
        return None
    project = os.getenv("DANG_GOOGLE_VOICE_PROJECT_ID", "").strip()
    if not project:
        raise RuntimeError("DANG_GOOGLE_VOICE_PROJECT_ID must be configured")
    region = os.getenv("DANG_GOOGLE_VOICE_REGION", "global").strip()
    token = GoogleADCAuthTokenSource()
    return StaffVoiceRuntime(
        stt=GoogleGemini35Transcribe(
            project_id=project, region=region, token_source=token, timeout_seconds=23,
        ),
        tts=GoogleGeminiEnterpriseTTS(
            project_id=project, region=region, token_source=token, timeout_seconds=18,
        ),
    )
