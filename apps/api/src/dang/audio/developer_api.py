from __future__ import annotations

import asyncio

from dang.audio.contracts import (
    AudioInput,
    AudioTranscription,
    SpeechSynthesisRequest,
    SpeechSynthesisResult,
    TranscriptSegment,
)


class GeminiDeveloperAPI:
    """API-key-only Gemini audio adapter using the google-genai SDK."""

    def __init__(self, *, api_key: str, stt_model: str, tts_model: str) -> None:
        if not api_key.strip():
            raise ValueError("GEMINI_API_KEY is required")
        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:
            raise RuntimeError("Install the google_genai dependency") from exc
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=90_000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        self.stt_model = stt_model
        self.tts_model = tts_model
        self.model_id = stt_model

    async def close(self) -> None:
        await asyncio.to_thread(self._client.close)

    async def synthesize(self, request: SpeechSynthesisRequest) -> SpeechSynthesisResult:
        from google.genai import types

        text_part = types.Part(text=request.text)
        if request.style_prompt.strip():
            text_part.speech_metadata = types.SpeechMetadata(
                style=request.style_prompt.strip()
            )
        speech_config = {
            "voice_config": {
                "prebuilt_voice_config": {"voice_name": request.voice_name}
            }
        }
        if request.language != "auto":
            speech_config["language_code"] = request.language

        response = await self._client.aio.models.generate_content(
            model=request.model_id or self.tts_model,
            contents=[types.Content(role="user", parts=[text_part])],
            config=types.GenerateContentConfig(
                response_modalities=["AUDIO"],
                speech_config=types.SpeechConfig(**speech_config),
            ),
        )
        candidates = getattr(response, "candidates", None) or []
        if not candidates:
            raise ValueError("Gemini TTS response did not contain candidates")
        content = getattr(candidates[0], "content", None)
        parts = getattr(content, "parts", None) or []
        audio_part = next(
            (
                part.inline_data
                for part in parts
                if getattr(part, "inline_data", None) is not None
            ),
            None,
        )
        if audio_part is None or not audio_part.data:
            raise ValueError("Gemini TTS response did not contain audio bytes")
        raw = bytes(audio_part.data)
        mime = (audio_part.mime_type or "audio/wav").lower()
        if mime not in {"audio/wav", "audio/x-wav"}:
            raise ValueError(f"Expected complete WAV from Gemini TTS, received {mime}")
        return SpeechSynthesisResult(
            audio=raw,
            mime_type=mime,
            provider_id="gemini-developer-api",
            model_id=request.model_id or self.tts_model,
            sample_rate_hz=24000,
        )

    async def transcribe(self, audio: AudioInput) -> AudioTranscription:
        from google.genai import types

        response = await self._client.aio.models.generate_content(
            model=self.stt_model,
            contents=[
                types.Part.from_bytes(data=audio.data, mime_type=audio.mime_type),
                (
                    "Transcribe the spoken audio verbatim. Return only the transcript, "
                    "preserving the original language."
                ),
            ],
            config=types.GenerateContentConfig(temperature=0),
        )
        transcript = (response.text or "").strip()
        if not transcript:
            raise ValueError("Gemini STT returned an empty transcript")
        language = audio.language if audio.language != "auto" else "und"
        return AudioTranscription(
            text=transcript,
            language=language,
            segments=(TranscriptSegment(text=transcript, language=language),),
            provider_id="gemini-developer-api",
            model_id=self.stt_model,
        )
