from __future__ import annotations

import asyncio
import base64

from dang.audio.contracts import (
    AudioInput,
    AudioTranscription,
    SpeechSynthesisRequest,
    SpeechSynthesisResult,
    TranscriptSegment,
)


class GeminiDeveloperAPI:
    """API-key-only Gemini audio adapter using the v1beta Gemini API."""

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
                api_version="v1beta",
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
        # Gemini 3.8 unary TTS currently returns a complete 24 kHz WAV file
        # containing LINEAR16 PCM; do not silently ignore other requested formats.
        if request.audio_encoding != "LINEAR16":
            raise ValueError("Gemini Developer API TTS currently supports LINEAR16 WAV output only")
        if request.sample_rate_hz not in (None, 24000):
            raise ValueError("Gemini Developer API TTS currently returns 24000 Hz audio only")

        text_item = {
            "type": "text",
            "text": request.text,
        }
        if request.style_prompt.strip():
            text_item["annotations"] = [{
                "type": "speech_metadata",
                "style": request.style_prompt.strip(),
            }]

        interaction = await self._client.aio.interactions.create(
            model=request.model_id or self.tts_model,
            input=[{
                "type": "user_input",
                "content": [text_item],
            }],
            response_format={"type": "audio"},
            generation_config={
                "speech_config": [{"voice": request.voice_name}],
            },
        )
        output_audio = getattr(interaction, "output_audio", None)
        encoded_audio = getattr(output_audio, "data", None)
        if not encoded_audio:
            raise ValueError("Gemini TTS response did not contain audio bytes")
        raw = (
            bytes(encoded_audio)
            if isinstance(encoded_audio, (bytes, bytearray))
            else base64.b64decode(encoded_audio)
        )
        if not raw:
            raise ValueError("Gemini TTS response contained empty audio bytes")
        return SpeechSynthesisResult(
            audio=raw,
            mime_type="audio/wav",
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
