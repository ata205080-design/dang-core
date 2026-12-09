from __future__ import annotations  # noqa: I001

from dataclasses import dataclass
from typing import Protocol


SUPPORTED_AUDIO_MIME_TYPES = frozenset({
    "audio/wav",
    "audio/mp3",
    "audio/mpeg",
    "audio/aiff",
    "audio/aac",
    "audio/ogg",
    "audio/flac",
})

SUPPORTED_TTS_ENCODINGS = frozenset({
    "LINEAR16",
    "ALAW",
    "MULAW",
    "MP3",
    "OGG_OPUS",
    "PCM",
})


@dataclass(frozen=True)
class AudioInput:
    data: bytes
    mime_type: str
    language: str = "auto"
    enable_word_timestamps: bool = False
    enable_speaker_diarization: bool = False

    def __post_init__(self) -> None:
        if not self.data:
            raise ValueError("Audio input cannot be empty")
        if self.mime_type not in SUPPORTED_AUDIO_MIME_TYPES:
            raise ValueError("Unsupported Google audio MIME type")
        if len(self.data) > 14 * 1024 * 1024:
            raise ValueError("Inline audio input exceeds the 15 MiB safety limit")
        if not self.language.strip() or len(self.language) > 63:
            raise ValueError("Audio language must be auto or a valid language tag")


@dataclass(frozen=True)
class TranscriptSegment:
    text: str
    language: str = "und"
    start_seconds: float | None = None
    end_seconds: float | None = None
    speaker_id: str | None = None


@dataclass(frozen=True)
class AudioTranscription:
    text: str
    language: str
    segments: tuple[TranscriptSegment, ...]
    provider_id: str
    model_id: str


@dataclass(frozen=True)
class LiveTranscriptionEvent:
    event_type: str
    text: str = ""
    language: str = "und"


@dataclass(frozen=True)
class LiveModelEvent:
    event_type: str
    text: str = ""
    audio: bytes | None = None
    mime_type: str | None = None
    language: str = "und"


@dataclass(frozen=True)
class AudioAnalysis:
    text: str
    provider_id: str
    model_id: str


@dataclass(frozen=True)
class SpeechSynthesisRequest:
    text: str
    language: str = "auto"
    voice_name: str = "Kore"
    style_prompt: str = ""
    model_id: str = "gemini-3.8-flash-lite-tts"
    audio_encoding: str = "LINEAR16"
    sample_rate_hz: int | None = None

    def __post_init__(self) -> None:
        if not self.text.strip():
            raise ValueError("Text to synthesize cannot be empty")
        if not self.language.strip() or len(self.language) > 63:
            raise ValueError("Speech language must be a language tag")
        if not self.voice_name.strip():
            raise ValueError("A Google TTS voice name is required")
        if not self.model_id.startswith("gemini-") or "tts" not in self.model_id:
            raise ValueError("Only Google Gemini TTS model IDs are accepted")
        if self.audio_encoding not in SUPPORTED_TTS_ENCODINGS:
            raise ValueError("Unsupported Google TTS audio encoding")
        if self.sample_rate_hz is not None and not 8000 <= self.sample_rate_hz <= 48000:
            raise ValueError("TTS sample rate must be between 8000 and 48000 Hz")
        if (
            len(self.text.encode("utf-8")) + len(self.style_prompt.encode("utf-8"))
            > 32_000
        ):
            raise ValueError("Google Gemini TTS request exceeds the 32,000-byte safety limit")


@dataclass(frozen=True)
class SpeechSynthesisResult:
    audio: bytes
    mime_type: str
    provider_id: str
    model_id: str
    sample_rate_hz: int | None = None


class GoogleAccessTokenSource(Protocol):
    async def get_access_token(self) -> str: ...


class AudioUnderstandingProvider(Protocol):
    async def analyze(self, audio: AudioInput, prompt: str) -> AudioAnalysis: ...


class SpeechToTextProvider(Protocol):
    async def transcribe(self, audio: AudioInput) -> AudioTranscription: ...


class TextToSpeechProvider(Protocol):
    async def synthesize(self, request: SpeechSynthesisRequest) -> SpeechSynthesisResult: ...
