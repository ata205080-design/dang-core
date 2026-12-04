from __future__ import annotations

from dataclasses import dataclass

from dang.audio.contracts import (
    AudioAnalysis,
    AudioInput,
    AudioTranscription,
    AudioUnderstandingProvider,
    GoogleAccessTokenSource,
    SpeechSynthesisRequest,
    SpeechSynthesisResult,
    SpeechToTextProvider,
    TextToSpeechProvider,
)
from dang.audio.developer_api import GeminiDeveloperAPI
from dang.audio.google import (
    GoogleADCAuthTokenSource,
    GoogleChirp3SpeechToText,
    GoogleGemini35LiveTranscribe,
    GoogleGemini35Transcribe,
    GoogleGemini38Live,
    GoogleGeminiAudioUnderstanding,
    GoogleGeminiEnterpriseTTS,
    GoogleGeminiTextToSpeech,
)
from dang.core.config import Settings, get_settings
from dang.models.execution import ModelExecutionRegistry, ModelExecutionRoute


@dataclass(frozen=True)
class AudioRuntime:
    transcriber: SpeechToTextProvider
    live_transcriber: GoogleGemini35LiveTranscribe
    live_audio: GoogleGemini38Live
    enterprise_tts: TextToSpeechProvider
    legacy_tts: TextToSpeechProvider
    understanding: AudioUnderstandingProvider | None
    tts_model_id: str
    max_upload_bytes: int = 14 * 1024 * 1024
    developer_api: GeminiDeveloperAPI | None = None

    def __post_init__(self) -> None:
        if not 1024 <= self.max_upload_bytes <= 14 * 1024 * 1024:
            raise ValueError("Audio upload limit must be between 1 KiB and 14 MiB")

    def execution_registry(self) -> ModelExecutionRegistry:
        """Return only the task/model pairs backed by adapters in this runtime."""
        registry = ModelExecutionRegistry()

        stt_model_id = getattr(self.transcriber, "model_id", "")
        if isinstance(stt_model_id, str) and stt_model_id.startswith("gemini-"):
            registry.register(ModelExecutionRoute(
                model_id=stt_model_id,
                surface="agent_platform_model_garden",
                task="speech_to_text",
                adapter_id="google-gemini-transcribe",
            ))

        registry.register(ModelExecutionRoute(
            model_id=self.tts_model_id,
            surface="gemini_developer_api",
            task="text_to_speech",
            adapter_id="google-genai-tts",
        ))
        for model_id in ("gemini-3.8-flash-lite-tts",):
            registry.register(ModelExecutionRoute(
                model_id=model_id,
                surface="agent_platform_model_garden",
                task="text_to_speech",
                adapter_id="google-agent-platform-tts",
            ))

        live_transcriber_id = getattr(self.live_transcriber, "model_id", "")
        if isinstance(live_transcriber_id, str) and live_transcriber_id.startswith("gemini-"):
            registry.register(ModelExecutionRoute(
                model_id=live_transcriber_id,
                surface="agent_platform_model_garden",
                task="speech_to_text",
                adapter_id="google-gemini-live-transcribe",
            ))

        live_audio_id = getattr(self.live_audio, "model_id", "")
        if isinstance(live_audio_id, str) and live_audio_id.startswith("gemini-"):
            registry.register(ModelExecutionRoute(
                model_id=live_audio_id,
                surface="agent_platform_model_garden",
                task="live_audio",
                adapter_id="google-gemini-live-audio",
            ))

        understanding_id = getattr(self.understanding, "model", "")
        if isinstance(understanding_id, str) and understanding_id.startswith("gemini-"):
            registry.register(ModelExecutionRoute(
                model_id=understanding_id,
                surface="gemini_developer_api",
                task="audio_understanding",
                adapter_id="google-gemini-audio-understanding",
            ))
        return registry

    async def close(self) -> None:
        closed: set[int] = set()
        for provider in (
            self.transcriber,
            self.enterprise_tts,
            self.legacy_tts,
            self.understanding,
            self.developer_api,
        ):
            if provider is None or id(provider) in closed:
                continue
            closed.add(id(provider))
            close = getattr(provider, "close", None)
            if callable(close):
                await close()

    async def transcribe(self, audio: AudioInput) -> AudioTranscription:
        return await self.transcriber.transcribe(audio)

    async def synthesize(
        self,
        request: SpeechSynthesisRequest,
    ) -> SpeechSynthesisResult:
        if request.model_id == self.tts_model_id:
            if self.developer_api is None:
                raise RuntimeError("GEMINI_API_KEY is required for the default Gemini Developer API TTS provider")
            return await self.developer_api.synthesize(request)
        if request.model_id in {
            "gemini-3.8-flash-tts",
            "gemini-3.8-flash-lite-tts",
        }:
            return await self.enterprise_tts.synthesize(request)
        if request.model_id in {
            "gemini-2.5-flash-tts",
            "gemini-2.5-pro-tts",
            "gemini-2.5-flash-lite-preview-tts",
        }:
            return await self.legacy_tts.synthesize(request)
        raise ValueError("The requested Google TTS model is not enabled in this runtime")

    async def analyze(self, audio: AudioInput, prompt: str) -> AudioAnalysis:
        if self.understanding is None:
            raise RuntimeError("Gemini audio understanding is not configured")
        return await self.understanding.analyze(audio, prompt)



def build_audio_runtime(settings: Settings | None = None) -> AudioRuntime:
    """Build Google-only audio model adapters using server-side credentials."""
    settings = settings or get_settings()
    project_id = settings.google_cloud_project.strip()
    region = settings.google_cloud_region.strip()
    if not project_id:
        raise RuntimeError("GOOGLE_CLOUD_PROJECT must be configured when DANG_AUDIO_ENABLED is true")
    if not region:
        raise RuntimeError("GOOGLE_CLOUD_REGION must be configured when DANG_AUDIO_ENABLED is true")
    token_source: GoogleAccessTokenSource = GoogleADCAuthTokenSource()

    gemini_api_key = (
        settings.gemini_api_key.get_secret_value().strip()
        or settings.dang_llm_gemini_api_key.get_secret_value().strip()
    )
    developer_api = (
        GeminiDeveloperAPI(
            api_key=gemini_api_key,
            stt_model=settings.dang_audio_stt_model.strip(),
            tts_model=settings.dang_audio_tts_model.strip(),
        )
        if gemini_api_key
        else None
    )
    stt_model = settings.dang_audio_stt_model.strip()
    if developer_api is not None and stt_model == "gemini-3.8-flash":
        transcriber: SpeechToTextProvider = developer_api
    elif stt_model == "gemini-3.5-transcribe":
        transcriber: SpeechToTextProvider = GoogleGemini35Transcribe(
            project_id=project_id,
            region=region,
            token_source=token_source,
        )
    elif stt_model == "chirp_3":
        transcriber = GoogleChirp3SpeechToText(
            project_id=project_id,
            region=settings.dang_chirp3_region.strip() or region,
            token_source=token_source,
        )
    else:
        raise RuntimeError(
            "DANG_AUDIO_STT_MODEL requires GEMINI_API_KEY for gemini-3.8-flash, "
            "or a configured Google Cloud provider model"
        )

    tts_model_id = settings.dang_audio_tts_model.strip()
    if tts_model_id not in {
        "gemini-3.8-flash-tts",
        "gemini-3.8-flash-lite-tts",
        "gemini-2.5-flash-tts",
        "gemini-2.5-pro-tts",
        "gemini-2.5-flash-lite-preview-tts",
    }:
        raise RuntimeError("DANG_AUDIO_TTS_MODEL is not an active supported Google TTS model")

    enterprise_tts = GoogleGeminiEnterpriseTTS(
        project_id=project_id,
        region=region,
        token_source=token_source,
    )
    legacy_tts = GoogleGeminiTextToSpeech(
        project_id=project_id,
        region=settings.dang_cloud_tts_region.strip() or region,
        token_source=token_source,
    )
    gemini_api_key = (
        settings.gemini_api_key.get_secret_value().strip()
        or settings.dang_llm_gemini_api_key.get_secret_value().strip()
    )
    understanding = (
        GoogleGeminiAudioUnderstanding(
            api_key=gemini_api_key,
            model=settings.dang_audio_understanding_model.strip(),
        )
        if gemini_api_key
        else None
    )
    return AudioRuntime(
        transcriber=transcriber,
        live_transcriber=GoogleGemini35LiveTranscribe(
            project_id=project_id,
            region=region,
        ),
        live_audio=GoogleGemini38Live(
            project_id=project_id,
            region=region,
        ),
        enterprise_tts=enterprise_tts,
        legacy_tts=legacy_tts,
        understanding=understanding,
        tts_model_id=tts_model_id,
        max_upload_bytes=settings.dang_audio_max_upload_bytes,
        developer_api=developer_api,
    )
