"""Selected server-only speech adapters from the existing DANG Google audio branch."""
from __future__ import annotations

import asyncio
import base64
import re
import threading
from collections.abc import Mapping
from typing import Any

import httpx

from dang.audio.contracts import (
    AudioInput, AudioTranscription, GoogleAccessTokenSource, SpeechSynthesisRequest,
    SpeechSynthesisResult, TranscriptSegment,
)
from dang.providers.contracts import (
    ProviderRejectedError, ProviderResponseInvalidError, ProviderUnavailableError,
)

_PROJECT_ID = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")

_REGION = re.compile(r"^[a-z][a-z0-9-]{0,62}$")

_AGENT_PLATFORM_TTS_MODEL_IDS = frozenset({
    "gemini-3.8-flash-tts",
    "gemini-3.8-flash-lite-tts",
})

def _agent_platform_host(region: str) -> str:
    if region == "global":
        return "aiplatform.googleapis.com"
    if region in {"us", "eu"}:
        return f"aiplatform.{region}.rep.googleapis.com"
    raise ValueError("Gemini Enterprise audio models require global, us, or eu location")

class GoogleADCAuthTokenSource:
    """Fetch short-lived Google Cloud OAuth tokens using Application Default Credentials."""

    def __init__(
        self,
        *,
        scopes: tuple[str, ...] = ("https://www.googleapis.com/auth/cloud-platform",),
    ) -> None:
        self._scopes = scopes
        self._credentials = None
        self._lock = threading.Lock()

    async def get_access_token(self) -> str:
        return await asyncio.to_thread(self._get_access_token_sync)

    def _get_access_token_sync(self) -> str:
        try:
            import google.auth
            from google.auth.transport.requests import Request
        except ImportError as exc:
            raise RuntimeError(
                "Install the optional voice dependency to use Google Cloud audio APIs"
            ) from exc

        with self._lock:
            if self._credentials is None:
                self._credentials, _ = google.auth.default(scopes=list(self._scopes))
            if not self._credentials.valid or self._credentials.expired:
                self._credentials.refresh(Request())
            token = self._credentials.token
        if not isinstance(token, str) or not token:
            raise ProviderUnavailableError("Google Cloud ADC did not return an access token")
        return token

class _GoogleCloudREST:
    def __init__(
        self,
        *,
        project_id: str,
        region: str,
        token_source: GoogleAccessTokenSource,
        timeout_seconds: float,
        client: httpx.AsyncClient | None,
    ) -> None:
        if not _PROJECT_ID.fullmatch(project_id):
            raise ValueError("A valid Google Cloud project ID is required")
        if not _REGION.fullmatch(region):
            raise ValueError("A valid Google Cloud region is required")
        self.project_id = project_id
        self.region = region
        self.token_source = token_source
        self._client = client or httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=False)
        self._owns_client = client is None

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def post_json(self, url: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        try:
            token = await self.token_source.get_access_token()
        except ProviderUnavailableError:
            raise
        except RuntimeError:
            raise
        except Exception as exc:
            raise ProviderUnavailableError(
                "Google Cloud authentication is temporarily unavailable"
            ) from exc
        try:
            response = await self._client.post(
                url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "x-goog-user-project": self.project_id,
                },
                json=dict(payload),
            )
        except httpx.TimeoutException as exc:
            raise ProviderUnavailableError("Google Cloud audio request timed out") from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError("Google Cloud audio request failed") from exc

        if response.status_code == 429 or response.status_code >= 500:
            raise ProviderUnavailableError(
                f"Google Cloud audio API is temporarily unavailable ({response.status_code})"
            )
        if not response.is_success:
            raise ProviderRejectedError(
                f"Google Cloud audio API rejected the request ({response.status_code})"
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise ProviderResponseInvalidError("Google Cloud returned invalid JSON") from exc
        if not isinstance(body, dict):
            raise ProviderResponseInvalidError("Google Cloud returned an invalid response object")
        return body

class GoogleGemini35Transcribe(_GoogleCloudREST):
    """Gemini 3.5 Transcribe for prerecorded audio through Agent Platform GenerateContent."""

    model_id = "gemini-3.5-transcribe"

    def __init__(
        self,
        *,
        project_id: str,
        region: str,
        token_source: GoogleAccessTokenSource,
        timeout_seconds: float = 180.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(
            project_id=project_id,
            region=region,
            token_source=token_source,
            timeout_seconds=timeout_seconds,
            client=client,
        )
        host = _agent_platform_host(region)
        self.url = (
            f"https://{host}/v1/projects/{project_id}/locations/{region}"
            f"/publishers/google/models/{self.model_id}:generateContent"
        )

    async def transcribe(self, audio: AudioInput) -> AudioTranscription:
        """Transcribe prerecorded audio; Live API streaming is a separate adapter."""
        transcription_config: dict[str, Any] = {"mode": "VERBATIM"}
        if audio.language != "auto":
            transcription_config["languageCodes"] = [audio.language]
        if audio.enable_word_timestamps:
            transcription_config["wordTimestamp"] = True
        if audio.enable_speaker_diarization:
            transcription_config["diarization"] = True
        payload = {
            "contents": [{
                "role": "user",
                "parts": [{
                    "inlineData": {
                        "mimeType": audio.mime_type,
                        "data": base64.b64encode(audio.data).decode("ascii"),
                    },
                }],
            }],
            "generationConfig": {
                "audioTranscriptionConfig": transcription_config,
            },
        }
        body = await self.post_json(self.url, payload)
        candidates = body.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise ProviderResponseInvalidError("Gemini Transcribe returned no candidates")
        candidate = candidates[0]
        content = candidate.get("content") if isinstance(candidate, dict) else None
        parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(parts, list):
            raise ProviderResponseInvalidError("Gemini Transcribe returned no content parts")

        text_parts: list[str] = []
        segments: list[TranscriptSegment] = []
        detected_language = "und"
        for part in parts:
            if not isinstance(part, dict):
                continue
            text = part.get("text")
            if isinstance(text, str) and text.strip():
                text_parts.append(text.strip())
            transcription = part.get("audioTranscription")
            if not isinstance(transcription, dict):
                continue
            part_language = transcription.get("languageCode") or transcription.get("language")
            if isinstance(part_language, str) and part_language:
                detected_language = part_language
            transcript_text = transcription.get("text")
            if (
                isinstance(transcript_text, str)
                and transcript_text.strip()
                and not text_parts
            ):
                text_parts.append(transcript_text.strip())
            words = transcription.get("words")
            if isinstance(words, list):
                segments.extend(self._segments_from_words(words, detected_language))
            elif isinstance(transcript_text, str) and transcript_text.strip():
                speaker = transcription.get("speakerLabel")
                segments.append(TranscriptSegment(
                    text=transcript_text.strip(),
                    language=detected_language,
                    speaker_id=str(speaker) if speaker is not None else None,
                ))

        transcript = " ".join(text_parts).strip()
        if not transcript and segments:
            transcript = " ".join(segment.text for segment in segments).strip()
        if not transcript:
            raise ProviderResponseInvalidError("Gemini Transcribe returned an empty transcript")
        if not segments:
            segments = [TranscriptSegment(text=transcript, language=detected_language)]
        language = detected_language
        if language == "und" and audio.language != "auto":
            language = audio.language
            segments = [
                TranscriptSegment(
                    text=segment.text,
                    language=language,
                    start_seconds=segment.start_seconds,
                    end_seconds=segment.end_seconds,
                    speaker_id=segment.speaker_id,
                )
                for segment in segments
            ]
        return AudioTranscription(
            text=transcript,
            language=language,
            segments=tuple(segments),
            provider_id="google-agent-platform",
            model_id=self.model_id,
        )

    @staticmethod
    def _segments_from_words(
        words: list[object],
        language: str,
    ) -> list[TranscriptSegment]:
        segments: list[TranscriptSegment] = []
        current_words: list[str] = []
        current_speaker: str | None = None
        start: float | None = None
        end: float | None = None

        def flush() -> None:
            nonlocal current_words, start, end
            if current_words:
                segments.append(TranscriptSegment(
                    text=" ".join(current_words),
                    language=language,
                    start_seconds=start,
                    end_seconds=end,
                    speaker_id=current_speaker,
                ))
            current_words = []
            start = None
            end = None

        for item in words:
            if not isinstance(item, dict):
                continue
            word = item.get("word")
            if not isinstance(word, str) or not word:
                continue
            speaker = item.get("speakerLabel")
            speaker_id = str(speaker) if speaker is not None else None
            if current_words and speaker_id != current_speaker:
                flush()
            if not current_words:
                current_speaker = speaker_id
                start = _duration_seconds(item.get("startOffset"))
            current_words.append(word)
            end = _duration_seconds(item.get("endOffset"))
        flush()
        return segments

class GoogleGeminiEnterpriseTTS(_GoogleCloudREST):
    """Google Gemini Enterprise Agent Platform adapter for current Gemini 3.8 TTS models."""

    def __init__(
        self,
        *,
        project_id: str,
        region: str,
        token_source: GoogleAccessTokenSource,
        timeout_seconds: float = 90.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(
            project_id=project_id,
            region=region,
            token_source=token_source,
            timeout_seconds=timeout_seconds,
            client=client,
        )
        host = _agent_platform_host(region)
        self.base_url = f"https://{host}/v1/projects/{project_id}/locations/{region}"

    async def synthesize(self, request: SpeechSynthesisRequest) -> SpeechSynthesisResult:
        if request.model_id not in _AGENT_PLATFORM_TTS_MODEL_IDS:
            raise ValueError("Only active Gemini 3.8 TTS models are supported by this adapter")
        audio_formats = {
            "LINEAR16": ("AUDIO_WAV", "audio/wav", 24000),
            "PCM": ("AUDIO_L16", "audio/l16", 24000),
            "MULAW": ("AUDIO_MULAW", "audio/mulaw", 8000),
            "ALAW": ("AUDIO_ALAW", "audio/alaw", 8000),
        }
        if request.audio_encoding not in audio_formats:
            raise ValueError(
                "Gemini 3.8 TTS supports LINEAR16, PCM, MULAW, or ALAW output; "
                "MP3 and OGG_OPUS require a separate encoder"
            )
        if request.sample_rate_hz is not None:
            raise ValueError("Gemini 3.8 TTS does not support a sample-rate override")
        response_format, output_mime_type, sample_rate = audio_formats[request.audio_encoding]
        speech_config: dict[str, Any] = {
            "voiceConfig": {"voice": request.voice_name}
        }
        if request.language != "auto":
            speech_config["languageCode"] = request.language
        parts: list[dict[str, Any]] = [{"text": request.text}]
        if request.style_prompt.strip():
            parts[0]["speechMetadata"] = {"style": request.style_prompt}
        payload = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "responseFormat": [{"audio": {"mimeType": response_format}}],
                "speechConfig": speech_config,
            },
        }
        url = (
            f"{self.base_url}/publishers/google/models/{request.model_id}:generateContent"
        )
        body = await self.post_json(url, payload)
        candidates = body.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise ProviderResponseInvalidError("Gemini 3.8 TTS returned no candidates")
        candidate = candidates[0]
        if not isinstance(candidate, dict) or candidate.get("finishReason") != "STOP":
            raise ProviderResponseInvalidError("Gemini 3.8 TTS did not finish audio generation")
        content = candidate.get("content")
        parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(parts, list):
            raise ProviderResponseInvalidError("Gemini 3.8 TTS response did not contain audio parts")
        audio_part = next(
            (
                part.get("inlineData")
                for part in parts
                if isinstance(part, dict) and isinstance(part.get("inlineData"), dict)
            ),
            None,
        )
        if not isinstance(audio_part, dict):
            raise ProviderResponseInvalidError("Gemini 3.8 TTS response did not contain inline audio")
        encoded = audio_part.get("data")
        if not isinstance(encoded, str) or not encoded:
            raise ProviderResponseInvalidError("Gemini 3.8 TTS returned empty audio data")
        try:
            audio = base64.b64decode(encoded, validate=True)
        except ValueError as exc:
            raise ProviderResponseInvalidError("Gemini 3.8 TTS returned invalid base64 audio") from exc
        if not audio:
            raise ProviderResponseInvalidError("Gemini 3.8 TTS returned an empty WAV payload")
        mime_type = audio_part.get("mimeType", output_mime_type)
        if mime_type != output_mime_type:
            raise ProviderResponseInvalidError("Gemini 3.8 TTS returned an unexpected audio format")
        return SpeechSynthesisResult(
            audio=audio,
            mime_type=output_mime_type,
            provider_id="google-agent-platform",
            model_id=request.model_id,
            sample_rate_hz=sample_rate,
        )

def _duration_seconds(value: object) -> float | None:
    if not isinstance(value, str) or not value.endswith("s"):
        return None
    try:
        return float(value[:-1])
    except ValueError:
        return None
