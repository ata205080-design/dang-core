from __future__ import annotations

import asyncio
import base64
import inspect
import re
import threading
from collections.abc import Mapping
from types import TracebackType
from typing import Any, Self

import httpx

from dang.audio.contracts import (
    AudioAnalysis,
    AudioInput,
    AudioTranscription,
    GoogleAccessTokenSource,
    LiveModelEvent,
    LiveTranscriptionEvent,
    SpeechSynthesisRequest,
    SpeechSynthesisResult,
    TranscriptSegment,
)
from dang.providers.contracts import (
    ProviderRejectedError,
    ProviderResponseInvalidError,
    ProviderUnavailableError,
)
from dang.providers.http_base import validate_provider_base_url

_PROJECT_ID = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
_REGION = re.compile(r"^[a-z][a-z0-9-]{0,62}$")
_CLOUD_TTS_MODEL_IDS = frozenset({
    "gemini-2.5-flash-tts",
    "gemini-2.5-pro-tts",
    "gemini-2.5-flash-lite-preview-tts",
})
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
_OUTPUT_MIME_TYPES = {
    "LINEAR16": "audio/wav",
    "ALAW": "audio/basic",
    "MULAW": "audio/basic",
    "MP3": "audio/mpeg",
    "OGG_OPUS": "audio/ogg",
    "PCM": "audio/pcm",
}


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
                "Install the optional google_cloud dependency to use Google Cloud audio APIs"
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
        self._client = client or httpx.AsyncClient(timeout=timeout_seconds)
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


class GoogleGeminiAudioUnderstanding:
    """Gemini audio understanding/transcription through the Interactions API."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-3.8-flash",
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        timeout_seconds: float = 90.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("Gemini API key is required")
        if not model.startswith("gemini-"):
            raise ValueError("Only Google Gemini audio models are accepted")
        self.model = model
        self.api_key = api_key
        self.url = validate_provider_base_url(
            base_url, allow_loopback_http=False
        ) + "/interactions"
        self._client = client or httpx.AsyncClient(timeout=timeout_seconds)
        self._owns_client = client is None

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def analyze(self, audio: AudioInput, prompt: str) -> AudioAnalysis:
        if not prompt.strip():
            raise ValueError("Audio analysis prompt cannot be empty")
        payload = {
            "model": self.model,
            "input": [
                {
                    "type": "text",
                    "text": (
                        f"{prompt.strip()}\n"
                        f"Spoken language preference: {audio.language}. "
                        "Preserve the original spoken language. Do not translate unless requested."
                    ),
                },
                {
                    "type": "audio",
                    "data": base64.b64encode(audio.data).decode("ascii"),
                    "mime_type": audio.mime_type,
                },
            ],
        }
        try:
            response = await self._client.post(
                self.url,
                headers={
                    "x-goog-api-key": self.api_key,
                    "Content-Type": "application/json",
                },
                json=payload,
            )
        except httpx.TimeoutException as exc:
            raise ProviderUnavailableError("Gemini audio request timed out") from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError("Gemini audio request failed") from exc
        if response.status_code == 429 or response.status_code >= 500:
            raise ProviderUnavailableError(
                f"Gemini audio API is temporarily unavailable ({response.status_code})"
            )
        if not response.is_success:
            raise ProviderRejectedError(
                f"Gemini audio API rejected the request ({response.status_code})"
            )
        try:
            body = response.json()
            text = body["output_text"]
            if not isinstance(text, str) or not text.strip():
                raise ValueError
        except (ValueError, KeyError, TypeError) as exc:
            raise ProviderResponseInvalidError(
                "Gemini audio response did not contain output_text"
            ) from exc
        return AudioAnalysis(
            text=text,
            provider_id="gemini",
            model_id=self.model,
        )


class GoogleChirp3SpeechToText(_GoogleCloudREST):
    """Google Cloud Speech-to-Text V2 Chirp 3 adapter with automatic language detection."""

    model_id = "chirp_3"

    def __init__(
        self,
        *,
        project_id: str,
        region: str,
        token_source: GoogleAccessTokenSource,
        timeout_seconds: float = 90.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if region == "global":
            raise ValueError("Chirp 3 requires a regional Speech-to-Text V2 endpoint")
        super().__init__(
            project_id=project_id,
            region=region,
            token_source=token_source,
            timeout_seconds=timeout_seconds,
            client=client,
        )
        self.url = (
            f"https://{region}-speech.googleapis.com/v2/projects/{project_id}"
            f"/locations/{region}/recognizers/_:recognize"
        )

    async def transcribe(self, audio: AudioInput) -> AudioTranscription:
        """Transcribe short-form audio; long recordings require the batch API."""
        if len(audio.data) > 10 * 1024 * 1024:
            raise ValueError("Chirp 3 synchronous audio input exceeds the 10 MiB limit")
        features: dict[str, Any] = {"enableAutomaticPunctuation": True}
        if audio.enable_word_timestamps:
            features["enableWordTimeOffsets"] = True
        if audio.enable_speaker_diarization:
            features["diarizationConfig"] = {}
        payload = {
            "config": {
                "autoDecodingConfig": {},
                "languageCodes": [audio.language],
                "model": self.model_id,
                "features": features,
            },
            "content": base64.b64encode(audio.data).decode("ascii"),
        }
        body = await self.post_json(self.url, payload)
        results = body.get("results")
        if not isinstance(results, list):
            raise ProviderResponseInvalidError("Chirp 3 response did not contain results")

        segments: list[TranscriptSegment] = []
        detected_languages: list[str] = []
        for result in results:
            if not isinstance(result, dict):
                continue
            alternatives = result.get("alternatives")
            if not isinstance(alternatives, list) or not alternatives:
                continue
            alternative = alternatives[0]
            if not isinstance(alternative, dict):
                continue
            transcript = alternative.get("transcript")
            if not isinstance(transcript, str) or not transcript.strip():
                continue
            language = result.get("languageCode") or (
                audio.language if audio.language != "auto" else "und"
            )
            if isinstance(language, str) and language:
                detected_languages.append(language)
            words = alternative.get("words")
            if isinstance(words, list) and words:
                grouped = self._segments_from_words(words, language)
                segments.extend(grouped)
            else:
                segments.append(TranscriptSegment(text=transcript, language=language))

        if not segments:
            raise ProviderResponseInvalidError("Chirp 3 returned no transcript segments")
        text = " ".join(segment.text for segment in segments).strip()
        language = detected_languages[0] if detected_languages else (
            audio.language if audio.language != "auto" else "und"
        )
        return AudioTranscription(
            text=text,
            language=language,
            segments=tuple(segments),
            provider_id="google-cloud-speech",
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
                segments.append(
                    TranscriptSegment(
                        text=" ".join(current_words),
                        language=language,
                        start_seconds=start,
                        end_seconds=end,
                        speaker_id=current_speaker,
                    )
                )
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


class GoogleGemini35LiveTranscribe:
    """Stateful Gemini 3.5 Live transcription session factory using Google Gen AI SDK."""

    model_id = "gemini-3.5-transcribe-live"

    def __init__(
        self,
        *,
        project_id: str,
        region: str,
        client: Any | None = None,
        setup_timeout_seconds: float = 30.0,
    ) -> None:
        if not _PROJECT_ID.fullmatch(project_id):
            raise ValueError("A valid Google Cloud project ID is required")
        _agent_platform_host(region)
        if not 1 <= setup_timeout_seconds <= 120:
            raise ValueError("Live transcription setup timeout must be between 1 and 120 seconds")
        self.project_id = project_id
        self.region = region
        self.client = client
        self.setup_timeout_seconds = setup_timeout_seconds

    def connect(
        self,
        *,
        language_codes: tuple[str, ...] = (),
        mode: str = "VERBATIM",
    ) -> _GoogleGeminiLiveTranscriptionSession:
        if mode not in {"VERBATIM", "SMART"}:
            raise ValueError("Gemini Live transcription mode must be VERBATIM or SMART")
        if len(language_codes) > 20 or any(
            not code.strip() or len(code) > 63 for code in language_codes
        ):
            raise ValueError("Gemini Live language hints must be valid non-empty language tags")
        config: dict[str, Any] = {
            "response_modalities": ["TEXT"],
            "input_audio_transcription": {"mode": mode},
        }
        if language_codes:
            config["input_audio_transcription"]["language_codes"] = list(language_codes)
        client = self.client
        owns_client = client is None
        if client is None:
            try:
                from google import genai
            except ImportError as exc:
                raise RuntimeError(
                    "Install the optional google_genai dependency for Gemini Live sessions"
                ) from exc
            client = genai.Client(
                enterprise=True,
                project=self.project_id,
                location=self.region,
            )
        return _GoogleGeminiLiveTranscriptionSession(
            client=client,
            model_id=self.model_id,
            config=config,
            setup_timeout_seconds=self.setup_timeout_seconds,
            owns_client=owns_client,
        )


class GoogleGemini38Live:
    """Gemini 3.8 Live bidirectional audio conversation session factory."""

    model_id = "gemini-3.8-live"

    def __init__(
        self,
        *,
        project_id: str,
        region: str,
        client: Any | None = None,
        setup_timeout_seconds: float = 30.0,
    ) -> None:
        if not _PROJECT_ID.fullmatch(project_id):
            raise ValueError("A valid Google Cloud project ID is required")
        if region not in {"us", "eu"}:
            raise ValueError("Gemini 3.8 Live currently requires the us or eu multi-region")
        _agent_platform_host(region)
        if not 1 <= setup_timeout_seconds <= 120:
            raise ValueError("Gemini Live setup timeout must be between 1 and 120 seconds")
        self.project_id = project_id
        self.region = region
        self.client = client
        self.setup_timeout_seconds = setup_timeout_seconds

    def connect(
        self,
        *,
        voice_name: str = "Kore",
        system_instruction: str = "",
        include_transcripts: bool = True,
    ) -> _GoogleGeminiLiveAudioSession:
        if not voice_name.strip() or len(voice_name) > 128:
            raise ValueError("A valid Google Live voice name is required")
        if len(system_instruction.encode("utf-8")) > 16_000:
            raise ValueError("Gemini Live system instruction exceeds 16,000 bytes")
        config: dict[str, Any] = {
            "response_modalities": ["AUDIO"],
            "speech_config": {
                "voice_config": {
                    "prebuilt_voice_config": {"voice_name": voice_name}
                }
            },
        }
        if system_instruction.strip():
            config["system_instruction"] = system_instruction.strip()
        if include_transcripts:
            config["input_audio_transcription"] = {}
            config["output_audio_transcription"] = {}
        client = self.client
        owns_client = client is None
        if client is None:
            try:
                from google import genai
            except ImportError as exc:
                raise RuntimeError(
                    "Install the optional google_genai dependency for Gemini Live sessions"
                ) from exc
            client = genai.Client(
                enterprise=True,
                project=self.project_id,
                location=self.region,
            )
        return _GoogleGeminiLiveAudioSession(
            client=client,
            model_id=self.model_id,
            config=config,
            setup_timeout_seconds=self.setup_timeout_seconds,
            owns_client=owns_client,
        )


class _GoogleGeminiLiveTranscriptionSession:
    def __init__(
        self,
        *,
        client: Any,
        model_id: str,
        config: dict[str, Any],
        setup_timeout_seconds: float,
        owns_client: bool = False,
    ) -> None:
        self._client = client
        self._owns_client = owns_client
        self._model_id = model_id
        self._config = config
        self._setup_timeout_seconds = setup_timeout_seconds
        self._context: Any | None = None
        self._session: Any | None = None
        self._messages: Any | None = None
        self._ready = False

    async def __aenter__(self) -> Self:
        self._context = self._client.aio.live.connect(
            model=self._model_id,
            config=self._config,
        )
        try:
            self._session = await self._context.__aenter__()
        except Exception as exc:
            await self._close_owned_client()
            raise ProviderUnavailableError(
                "Google Gemini Live could not establish a session"
            ) from exc
        self._messages = self._session.receive().__aiter__()
        try:
            while True:
                message = await asyncio.wait_for(
                    anext(self._messages),
                    timeout=self._setup_timeout_seconds,
                )
                setup_complete = getattr(message, "setup_complete", None)
                if setup_complete is None:
                    setup_complete = getattr(message, "setupComplete", None)
                if setup_complete is not None:
                    self._ready = True
                    return self
        except (TimeoutError, StopAsyncIteration) as exc:
            await self.__aexit__(None, None, None)
            raise ProviderUnavailableError(
                "Gemini Live did not complete session setup before the timeout"
            ) from exc

    async def send_audio_chunk(
        self,
        data: bytes,
        *,
        sample_rate_hz: int = 16000,
    ) -> None:
        if not self._ready or self._session is None:
            raise RuntimeError("Gemini Live session is not ready")
        if not data:
            raise ValueError("Live audio chunk cannot be empty")
        if sample_rate_hz not in {8000, 16000, 24000, 48000}:
            raise ValueError("Live PCM sample rate must be 8, 16, 24, or 48 kHz")
        if len(data) > 256 * 1024:
            raise ValueError("Live audio chunks must not exceed 256 KiB")
        await self._session.send_realtime_input(
            audio={
                "data": data,
                "mime_type": f"audio/pcm;rate={sample_rate_hz}",
            }
        )

    async def end_audio_turn(self) -> None:
        if not self._ready or self._session is None:
            raise RuntimeError("Gemini Live session is not ready")
        await self._session.send_realtime_input(audio_stream_end=True)

    async def receive_events(self):
        if not self._ready or self._messages is None:
            raise RuntimeError("Gemini Live session is not ready")
        async for message in self._messages:
            server_content = getattr(message, "server_content", None)
            if server_content is None:
                server_content = getattr(message, "serverContent", None)
            if server_content is None:
                continue
            interim = getattr(server_content, "interim_input_transcription", None)
            if interim is None:
                interim = getattr(server_content, "interimInputTranscription", None)
            final = getattr(server_content, "input_transcription", None)
            if final is None:
                final = getattr(server_content, "inputTranscription", None)
            if interim is not None:
                text = getattr(interim, "text", "")
                if text:
                    yield LiveTranscriptionEvent(event_type="interim", text=text)
            if final is not None:
                text = getattr(final, "text", "")
                if text:
                    yield LiveTranscriptionEvent(event_type="final", text=text)
            if getattr(server_content, "interrupted", False):
                yield LiveTranscriptionEvent(event_type="interrupted")
            if getattr(server_content, "turn_complete", False):
                yield LiveTranscriptionEvent(event_type="turn_complete")

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._ready = False
        try:
            if self._context is not None:
                await self._context.__aexit__(exc_type, exc, traceback)
        finally:
            await self._close_owned_client()
            self._session = None
            self._messages = None
            self._context = None

    async def _close_owned_client(self) -> None:
        if not self._owns_client:
            return
        close = getattr(self._client, "close", None)
        if callable(close):
            result = close()
            if inspect.isawaitable(result):
                await result
        self._owns_client = False


class _GoogleGeminiLiveAudioSession(_GoogleGeminiLiveTranscriptionSession):
    async def receive_events(self):
        if not self._ready or self._messages is None:
            raise RuntimeError("Gemini Live session is not ready")
        async for message in self._messages:
            server_content = getattr(message, "server_content", None)
            if server_content is None:
                server_content = getattr(message, "serverContent", None)
            if server_content is not None:
                interim = getattr(server_content, "interim_input_transcription", None)
                if interim is None:
                    interim = getattr(server_content, "interimInputTranscription", None)
                final = getattr(server_content, "input_transcription", None)
                if final is None:
                    final = getattr(server_content, "inputTranscription", None)
                output = getattr(server_content, "output_transcription", None)
                if output is None:
                    output = getattr(server_content, "outputTranscription", None)
                for event_type, transcription in (
                    ("input_interim", interim),
                    ("input_final", final),
                    ("output_transcript", output),
                ):
                    text = getattr(transcription, "text", "") if transcription else ""
                    if text:
                        yield LiveModelEvent(event_type=event_type, text=text)
                model_turn = getattr(server_content, "model_turn", None)
                if model_turn is None:
                    model_turn = getattr(server_content, "modelTurn", None)
                parts = getattr(model_turn, "parts", None) if model_turn else None
                for part in parts or []:
                    text = getattr(part, "text", "")
                    if text:
                        yield LiveModelEvent(event_type="text", text=text)
                    inline_data = getattr(part, "inline_data", None)
                    if inline_data is None:
                        inline_data = getattr(part, "inlineData", None)
                    if inline_data is not None:
                        data = getattr(inline_data, "data", None)
                        mime_type = getattr(inline_data, "mime_type", None) or "audio/pcm;rate=24000"
                        if isinstance(data, str):
                            try:
                                data = base64.b64decode(data, validate=True)
                            except ValueError as exc:
                                raise ProviderResponseInvalidError(
                                    "Gemini Live returned invalid base64 audio"
                                ) from exc
                        if isinstance(data, bytes) and data:
                            yield LiveModelEvent(
                                event_type="audio",
                                audio=data,
                                mime_type=mime_type,
                            )
                if getattr(server_content, "interrupted", False):
                    yield LiveModelEvent(event_type="interrupted")
                if getattr(server_content, "turn_complete", False):
                    yield LiveModelEvent(event_type="turn_complete")
                continue
            for event_type, key in (
                ("input_final", "input_transcription"),
                ("output_transcript", "output_transcription"),
            ):
                transcription = getattr(message, key, None)
                if transcription is None:
                    camel_key = "inputTranscription" if key == "input_transcription" else "outputTranscription"
                    transcription = getattr(message, camel_key, None)
                text = getattr(transcription, "text", "") if transcription else ""
                if text:
                    yield LiveModelEvent(event_type=event_type, text=text)



class GoogleGeminiTextToSpeech(_GoogleCloudREST):
    """Google Cloud Text-to-Speech adapter for Gemini-TTS models."""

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
        host = "texttospeech.googleapis.com" if region == "global" else f"{region}-texttospeech.googleapis.com"
        self.url = f"https://{host}/v1/text:synthesize"

    async def synthesize(self, request: SpeechSynthesisRequest) -> SpeechSynthesisResult:
        if request.model_id not in _CLOUD_TTS_MODEL_IDS:
            raise ValueError(
                "This adapter supports only Gemini-TTS models exposed by Cloud Text-to-Speech; "
                "Gemini 3.8 TTS requires the Agent Platform API adapter"
            )
        if len(request.text.encode("utf-8")) > 4000:
            raise ValueError("Cloud Text-to-Speech Gemini-TTS text exceeds 4000 bytes")
        if len(request.style_prompt.encode("utf-8")) > 4000:
            raise ValueError("Cloud Text-to-Speech Gemini-TTS prompt exceeds 4000 bytes")
        if len(request.text.encode("utf-8")) + len(request.style_prompt.encode("utf-8")) > 8000:
            raise ValueError("Cloud Text-to-Speech Gemini-TTS combined input exceeds 8000 bytes")
        if request.language == "auto":
            raise ValueError(
                "Legacy Cloud Text-to-Speech requires an explicit BCP-47 language code"
            )
        audio_config: dict[str, Any] = {"audioEncoding": request.audio_encoding}
        if request.sample_rate_hz is not None:
            audio_config["sampleRateHertz"] = request.sample_rate_hz
        payload = {
            "input": {"text": request.text, "prompt": request.style_prompt},
            "voice": {
                "languageCode": request.language,
                "name": request.voice_name,
                "modelName": request.model_id,
            },
            "audioConfig": audio_config,
        }
        body = await self.post_json(self.url, payload)
        encoded = body.get("audioContent")
        if not isinstance(encoded, str) or not encoded:
            raise ProviderResponseInvalidError("Gemini-TTS response did not contain audioContent")
        try:
            audio = base64.b64decode(encoded, validate=True)
        except ValueError as exc:
            raise ProviderResponseInvalidError("Gemini-TTS returned invalid base64 audio") from exc
        if not audio:
            raise ProviderResponseInvalidError("Gemini-TTS returned an empty audio payload")
        return SpeechSynthesisResult(
            audio=audio,
            mime_type=_OUTPUT_MIME_TYPES[request.audio_encoding],
            provider_id="google-cloud-tts",
            model_id=request.model_id,
            sample_rate_hz=request.sample_rate_hz,
        )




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
