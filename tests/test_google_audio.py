import base64
import json
from types import SimpleNamespace

import httpx
import pytest

from dang.audio.contracts import AudioInput, SpeechSynthesisRequest
from dang.audio.google import (
    GoogleChirp3SpeechToText,
    GoogleGemini35LiveTranscribe,
    GoogleGemini35Transcribe,
    GoogleGemini38Live,
    GoogleGeminiAudioUnderstanding,
    GoogleGeminiEnterpriseTTS,
    GoogleGeminiTextToSpeech,
)
from dang.providers.contracts import ProviderResponseInvalidError, ProviderUnavailableError


class TokenSource:
    async def get_access_token(self):
        return "google-cloud-test-token"


def test_audio_contracts_accept_open_language_tags_and_reject_bad_media():
    request = AudioInput(
        data=b"audio",
        mime_type="audio/wav",
        language="zh-Hant-TW",
    )
    assert request.language == "zh-Hant-TW"
    with pytest.raises(ValueError, match="MIME type"):
        AudioInput(data=b"audio", mime_type="audio/x-unknown")
    with pytest.raises(ValueError, match="language"):
        AudioInput(data=b"audio", mime_type="audio/wav", language="")


@pytest.mark.asyncio
async def test_gemini_audio_understanding_uses_interactions_api_and_preserves_language():
    seen = {}

    async def handler(request):
        seen["url"] = str(request.url)
        seen["headers"] = request.headers
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"output_text": "Bonjour, comment allez-vous?"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = GoogleGeminiAudioUnderstanding(
        api_key="gemini-test-key",
        client=client,
    )
    result = await provider.analyze(
        AudioInput(data=b"audio-bytes", mime_type="audio/mp3", language="fr-FR"),
        "Transcribe the speech",
    )

    assert seen["url"].endswith("/v1beta/interactions")
    assert seen["headers"]["x-goog-api-key"] == "gemini-test-key"
    assert seen["body"]["model"] == "gemini-3.8-flash"
    assert seen["body"]["input"][0]["text"].find("fr-FR") >= 0
    assert seen["body"]["input"][1]["type"] == "audio"
    assert seen["body"]["input"][1]["data"] == base64.b64encode(b"audio-bytes").decode()
    assert result.text == "Bonjour, comment allez-vous?"
    assert result.model_id == "gemini-3.8-flash"
    await client.aclose()


@pytest.mark.asyncio
async def test_chirp3_uses_auto_language_detection_and_parses_speakers_and_timestamps():
    seen = {}

    async def handler(request):
        seen["url"] = str(request.url)
        seen["headers"] = request.headers
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "results": [{
                    "languageCode": "ja-JP",
                    "alternatives": [{
                        "transcript": "こんにちは 世界",
                        "words": [
                            {"word": "こんにちは", "startOffset": "0.1s", "endOffset": "0.5s", "speakerLabel": "1"},
                            {"word": "世界", "startOffset": "0.6s", "endOffset": "0.9s", "speakerLabel": "1"},
                        ],
                    }],
                }],
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = GoogleChirp3SpeechToText(
        project_id="dang-test-123",
        region="europe-west1",
        token_source=TokenSource(),
        client=client,
    )
    result = await provider.transcribe(
        AudioInput(
            data=b"wav",
            mime_type="audio/wav",
            language="auto",
            enable_word_timestamps=True,
            enable_speaker_diarization=True,
        )
    )

    assert seen["url"] == (
        "https://europe-west1-speech.googleapis.com/v2/projects/dang-test-123"
        "/locations/europe-west1/recognizers/_:recognize"
    )
    assert seen["headers"]["Authorization"] == "Bearer google-cloud-test-token"
    assert seen["body"]["config"]["model"] == "chirp_3"
    assert seen["body"]["config"]["languageCodes"] == ["auto"]
    assert seen["body"]["config"]["features"]["enableWordTimeOffsets"] is True
    assert "diarizationConfig" in seen["body"]["config"]["features"]
    assert result.language == "ja-JP"
    assert result.text == "こんにちは 世界"
    assert result.segments[0].speaker_id == "1"
    assert result.segments[0].start_seconds == 0.1
    assert result.segments[0].end_seconds == 0.9
    await client.aclose()


@pytest.mark.asyncio
async def test_gemini_tts_uses_cloud_text_to_speech_and_returns_audio_bytes():
    seen = {}

    async def handler(request):
        seen["url"] = str(request.url)
        seen["headers"] = request.headers
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"audioContent": base64.b64encode(b"mp3-audio").decode()},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = GoogleGeminiTextToSpeech(
        project_id="dang-test-123",
        region="eu",
        token_source=TokenSource(),
        client=client,
    )
    result = await provider.synthesize(
        SpeechSynthesisRequest(
            text="Guten Morgen",
            language="de-DE",
            voice_name="Kore",
            style_prompt="Speak warmly and naturally",
            model_id="gemini-2.5-flash-tts",
            audio_encoding="MP3",
        )
    )

    assert seen["url"] == "https://eu-texttospeech.googleapis.com/v1/text:synthesize"
    assert seen["headers"]["Authorization"] == "Bearer google-cloud-test-token"
    assert seen["body"]["input"]["text"] == "Guten Morgen"
    assert seen["body"]["input"]["prompt"] == "Speak warmly and naturally"
    assert seen["body"]["voice"]["languageCode"] == "de-DE"
    assert seen["body"]["voice"]["modelName"] == "gemini-2.5-flash-tts"
    assert result.audio == b"mp3-audio"
    assert result.mime_type == "audio/mpeg"
    await client.aclose()


@pytest.mark.asyncio
async def test_chirp3_retries_rate_limited_google_cloud_requests():
    async def handler(request):
        return httpx.Response(429, json={"error": {"message": "quota"}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = GoogleChirp3SpeechToText(
        project_id="dang-test-123",
        region="us",
        token_source=TokenSource(),
        client=client,
    )
    with pytest.raises(ProviderUnavailableError, match="temporarily unavailable"):
        await provider.transcribe(AudioInput(data=b"wav", mime_type="audio/wav"))
    await client.aclose()


def test_tts_contract_rejects_non_google_models_and_oversized_text():
    with pytest.raises(ValueError, match="Google Gemini TTS"):
        SpeechSynthesisRequest(
            text="hello",
            language="en-US",
            voice_name="Kore",
            model_id="openai-tts",
        )
    with pytest.raises(ValueError, match="32,000-byte"):
        SpeechSynthesisRequest(
            text="x" * 32001,
            language="en-US",
            voice_name="Kore",
        )



@pytest.mark.asyncio
async def test_cloud_tts_adapter_rejects_agent_platform_only_gemini_38_models():
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"audioContent": "YXVkaW8="})
    ))
    provider = GoogleGeminiTextToSpeech(
        project_id="dang-test-123",
        region="global",
        token_source=TokenSource(),
        client=client,
    )
    request = SpeechSynthesisRequest(
        text="Hello",
        language="en-US",
        voice_name="Kore",
        model_id="gemini-3.8-flash-tts",
    )
    with pytest.raises(ValueError, match="Agent Platform API adapter"):
        await provider.synthesize(request)
    await client.aclose()



@pytest.mark.asyncio
async def test_gemini_38_enterprise_tts_uses_agent_platform_generate_content():
    seen = {}

    async def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "candidates": [{
                    "finishReason": "STOP",
                    "content": {
                        "parts": [{
                            "inlineData": {
                                "mimeType": "audio/wav",
                                "data": base64.b64encode(b"RIFF-wav").decode(),
                            }
                        }]
                    },
                }]
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = GoogleGeminiEnterpriseTTS(
        project_id="dang-test-123",
        region="global",
        token_source=TokenSource(),
        client=client,
    )
    result = await provider.synthesize(
        SpeechSynthesisRequest(
            text="Hello there",
            language="en-US",
            voice_name="Kore",
            style_prompt="Warm and natural",
            model_id="gemini-3.8-flash-lite-tts",
        )
    )

    assert seen["url"] == (
        "https://aiplatform.googleapis.com/v1/projects/dang-test-123/locations/global/"
        "publishers/google/models/gemini-3.8-flash-lite-tts:generateContent"
    )
    assert seen["body"]["generationConfig"]["responseModalities"] == ["AUDIO"]
    assert seen["body"]["generationConfig"]["responseFormat"] == [
        {"audio": {"mimeType": "AUDIO_WAV"}}
    ]
    assert seen["body"]["generationConfig"]["speechConfig"]["languageCode"] == "en-US"
    assert seen["body"]["generationConfig"]["speechConfig"]["voiceConfig"]["voice"] == "Kore"
    assert seen["body"]["contents"][0]["parts"][0]["speechMetadata"]["style"] == "Warm and natural"
    assert result.audio == b"RIFF-wav"
    assert result.mime_type == "audio/wav"
    assert result.sample_rate_hz == 24000
    await client.aclose()


@pytest.mark.asyncio
async def test_cloud_tts_adapter_rejects_shutdown_gemini_31_preview_model():
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"audioContent": "YXVkaW8="})
    ))
    provider = GoogleGeminiTextToSpeech(
        project_id="dang-test-123",
        region="global",
        token_source=TokenSource(),
        client=client,
    )
    request = SpeechSynthesisRequest(
        text="Hello",
        language="en-US",
        voice_name="Kore",
        model_id="gemini-3.1-flash-tts-preview",
    )
    with pytest.raises(ValueError, match="Cloud Text-to-Speech"):
        await provider.synthesize(request)
    await client.aclose()



@pytest.mark.asyncio
async def test_gemini_35_transcribe_uses_eu_agent_platform_and_auto_language_detection():
    seen = {}

    async def handler(request):
        seen["url"] = str(request.url)
        seen["headers"] = request.headers
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "candidates": [{
                    "content": {
                        "parts": [
                            {"text": "Guten Morgen zusammen."},
                            {
                                "audioTranscription": {
                                    "text": "Guten Morgen zusammen.",
                                    "languageCode": "de-DE",
                                    "words": [
                                        {
                                            "word": "Guten",
                                            "startOffset": "0.1s",
                                            "endOffset": "0.3s",
                                            "speakerLabel": "speaker_1",
                                        },
                                        {
                                            "word": "Morgen",
                                            "startOffset": "0.3s",
                                            "endOffset": "0.6s",
                                            "speakerLabel": "speaker_1",
                                        },
                                        {
                                            "word": "zusammen.",
                                            "startOffset": "0.7s",
                                            "endOffset": "1.1s",
                                            "speakerLabel": "speaker_2",
                                        },
                                    ],
                                }
                            },
                        ],
                    },
                    "finishReason": "STOP",
                }]
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = GoogleGemini35Transcribe(
        project_id="dang-test-123",
        region="eu",
        token_source=TokenSource(),
        client=client,
    )
    result = await provider.transcribe(
        AudioInput(
            data=b"recorded-audio",
            mime_type="audio/wav",
            language="auto",
            enable_word_timestamps=True,
            enable_speaker_diarization=True,
        )
    )

    assert seen["url"] == (
        "https://aiplatform.eu.rep.googleapis.com/v1/projects/dang-test-123/"
        "locations/eu/publishers/google/models/gemini-3.5-transcribe:generateContent"
    )
    assert seen["headers"]["Authorization"] == "Bearer google-cloud-test-token"
    config = seen["body"]["generationConfig"]["audioTranscriptionConfig"]
    assert config["mode"] == "VERBATIM"
    assert config["wordTimestamp"] is True
    assert config["diarization"] is True
    assert "languageCodes" not in config
    assert result.text == "Guten Morgen zusammen."
    assert result.language == "de-DE"
    assert len(result.segments) == 2
    assert result.segments[0].speaker_id == "speaker_1"
    assert result.segments[0].start_seconds == 0.1
    assert result.segments[0].end_seconds == 0.6
    assert result.segments[1].speaker_id == "speaker_2"
    await client.aclose()


@pytest.mark.asyncio
async def test_gemini_35_transcribe_passes_explicit_locale_without_language_allowlist():
    seen = {}

    async def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "你好"}]}}]},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = GoogleGemini35Transcribe(
        project_id="dang-test-123",
        region="global",
        token_source=TokenSource(),
        client=client,
    )
    result = await provider.transcribe(
        AudioInput(data=b"audio", mime_type="audio/mp3", language="zh-Hant-TW")
    )

    assert seen["body"]["generationConfig"]["audioTranscriptionConfig"]["languageCodes"] == [
        "zh-Hant-TW"
    ]
    assert result.language == "zh-Hant-TW"
    assert result.text == "你好"
    await client.aclose()


@pytest.mark.asyncio
async def test_gemini_35_transcribe_rejects_empty_response():
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"candidates": []})
    ))
    provider = GoogleGemini35Transcribe(
        project_id="dang-test-123",
        region="us",
        token_source=TokenSource(),
        client=client,
    )
    with pytest.raises(ProviderResponseInvalidError, match="no candidates"):
        await provider.transcribe(AudioInput(data=b"audio", mime_type="audio/wav"))
    await client.aclose()


@pytest.mark.asyncio
async def test_gemini_38_tts_uses_europe_multi_region_endpoint():
    seen = {}

    async def handler(request):
        seen["url"] = str(request.url)
        return httpx.Response(
            200,
            json={
                "candidates": [{
                    "finishReason": "STOP",
                    "content": {
                        "parts": [{
                            "inlineData": {
                                "mimeType": "audio/wav",
                                "data": base64.b64encode(b"RIFF-wav").decode(),
                            }
                        }]
                    },
                }]
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = GoogleGeminiEnterpriseTTS(
        project_id="dang-test-123",
        region="eu",
        token_source=TokenSource(),
        client=client,
    )
    await provider.synthesize(
        SpeechSynthesisRequest(
            text="Guten Morgen",
            language="de-DE",
            voice_name="Kore",
            model_id="gemini-3.8-flash-lite-tts",
        )
    )
    assert seen["url"].startswith("https://aiplatform.eu.rep.googleapis.com/")
    await client.aclose()



@pytest.mark.asyncio
async def test_gemini_38_tts_supports_mulaw_for_interoperable_audio_pipelines():
    seen = {}

    async def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "candidates": [{
                    "finishReason": "STOP",
                    "content": {
                        "parts": [{
                            "inlineData": {
                                "mimeType": "audio/mulaw",
                                "data": base64.b64encode(b"mulaw").decode(),
                            }
                        }]
                    },
                }]
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = GoogleGeminiEnterpriseTTS(
        project_id="dang-test-123",
        region="global",
        token_source=TokenSource(),
        client=client,
    )
    result = await provider.synthesize(
        SpeechSynthesisRequest(
            text="Hello",
            language="en-US",
            voice_name="Kore",
            model_id="gemini-3.8-flash-lite-tts",
            audio_encoding="MULAW",
        )
    )
    assert seen["body"]["generationConfig"]["responseFormat"] == [
        {"audio": {"mimeType": "AUDIO_MULAW"}}
    ]
    assert result.audio == b"mulaw"
    assert result.mime_type == "audio/mulaw"
    assert result.sample_rate_hz == 8000
    await client.aclose()


@pytest.mark.asyncio
async def test_gemini_38_tts_rejects_mp3_without_silent_format_mismatch():
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={})
    ))
    provider = GoogleGeminiEnterpriseTTS(
        project_id="dang-test-123",
        region="global",
        token_source=TokenSource(),
        client=client,
    )
    with pytest.raises(ValueError, match="MP3 and OGG_OPUS"):
        await provider.synthesize(
            SpeechSynthesisRequest(
                text="Hello",
                language="en-US",
                voice_name="Kore",
                model_id="gemini-3.8-flash-lite-tts",
                audio_encoding="MP3",
            )
        )
    await client.aclose()



@pytest.mark.asyncio
async def test_legacy_cloud_tts_enforces_its_own_text_size_limit():
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"audioContent": "YXVkaW8="})
    ))
    provider = GoogleGeminiTextToSpeech(
        project_id="dang-test-123",
        region="global",
        token_source=TokenSource(),
        client=client,
    )
    with pytest.raises(ValueError, match="text exceeds 4000 bytes"):
        await provider.synthesize(
            SpeechSynthesisRequest(
                text="x" * 4001,
                language="en-US",
                voice_name="Kore",
                model_id="gemini-2.5-flash-tts",
            )
        )
    await client.aclose()



class FakeLiveSession:
    def __init__(self):
        self.sent = []
        self._messages = [
            SimpleNamespace(setup_complete=SimpleNamespace()),
            SimpleNamespace(
                server_content=SimpleNamespace(
                    interim_input_transcription=SimpleNamespace(text="Hallo"),
                    input_transcription=None,
                    interrupted=False,
                    turn_complete=False,
                )
            ),
            SimpleNamespace(
                server_content=SimpleNamespace(
                    interim_input_transcription=None,
                    input_transcription=SimpleNamespace(text="Hallo zusammen."),
                    interrupted=False,
                    turn_complete=True,
                )
            ),
        ]

    async def receive(self):
        for message in self._messages:
            yield message

    async def send_realtime_input(self, **kwargs):
        self.sent.append(kwargs)


class FakeLiveContext:
    def __init__(self, session):
        self.session = session
        self.exited = False

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, exc_type, exc, traceback):
        self.exited = True


class FakeLiveClient:
    def __init__(self, session):
        self.session = session
        self.context = FakeLiveContext(session)
        self.calls = []
        self.aio = SimpleNamespace(
            live=SimpleNamespace(connect=self.connect)
        )

    def connect(self, **kwargs):
        self.calls.append(kwargs)
        return self.context


@pytest.mark.asyncio
async def test_gemini_35_live_transcribe_waits_for_setup_and_streams_events():
    session = FakeLiveSession()
    client = FakeLiveClient(session)
    provider = GoogleGemini35LiveTranscribe(
        project_id="dang-test-123",
        region="eu",
        client=client,
    )

    async with provider.connect() as live:
        assert client.calls[0]["model"] == "gemini-3.5-transcribe-live"
        assert client.calls[0]["config"]["response_modalities"] == ["TEXT"]
        assert "language_codes" not in client.calls[0]["config"]["input_audio_transcription"]
        await live.send_audio_chunk(b"pcm-frame")
        await live.end_audio_turn()
        events = [event async for event in live.receive_events()]

    assert session.sent[0]["audio"]["data"] == b"pcm-frame"
    assert session.sent[0]["audio"]["mime_type"] == "audio/pcm;rate=16000"
    assert session.sent[1] == {"audio_stream_end": True}
    assert [(event.event_type, event.text) for event in events] == [
        ("interim", "Hallo"),
        ("final", "Hallo zusammen."),
        ("turn_complete", ""),
    ]
    assert client.context.exited is True


def test_gemini_live_transcribe_accepts_open_language_hints_and_rejects_bad_modes():
    provider = GoogleGemini35LiveTranscribe(
        project_id="dang-test-123",
        region="global",
        client=FakeLiveClient(FakeLiveSession()),
    )
    live = provider.connect(language_codes=("zh-Hant-TW", "pt-BR"), mode="SMART")
    assert live._config["input_audio_transcription"] == {
        "mode": "SMART",
        "language_codes": ["zh-Hant-TW", "pt-BR"],
    }
    with pytest.raises(ValueError, match="VERBATIM or SMART"):
        provider.connect(mode="UNKNOWN")
    with pytest.raises(ValueError, match="language hints"):
        provider.connect(language_codes=("",))



@pytest.mark.asyncio
async def test_gemini_38_live_streams_input_and_returns_audio_transcripts():
    session = FakeLiveSession()
    session._messages = [
        SimpleNamespace(setup_complete=SimpleNamespace()),
        SimpleNamespace(
            server_content=SimpleNamespace(
                interim_input_transcription=SimpleNamespace(text="Hi"),
                input_transcription=SimpleNamespace(text="Hi there"),
                output_transcription=SimpleNamespace(text="Hello back"),
                model_turn=SimpleNamespace(
                    parts=[
                        SimpleNamespace(text="Hello back", inline_data=None),
                        SimpleNamespace(
                            text="",
                            inline_data=SimpleNamespace(
                                data=b"pcm-output",
                                mime_type="audio/pcm;rate=24000",
                            ),
                        ),
                    ]
                ),
                interrupted=False,
                turn_complete=True,
            )
        ),
    ]
    client = FakeLiveClient(session)
    provider = GoogleGemini38Live(
        project_id="dang-test-123",
        region="eu",
        client=client,
    )

    async with provider.connect(
        voice_name="Kore",
        system_instruction="Be concise and helpful",
    ) as live:
        config = client.calls[0]["config"]
        assert client.calls[0]["model"] == "gemini-3.8-live"
        assert config["response_modalities"] == ["AUDIO"]
        assert config["speech_config"]["voice_config"]["prebuilt_voice_config"] == {
            "voice_name": "Kore"
        }
        assert config["system_instruction"] == "Be concise and helpful"
        assert config["input_audio_transcription"] == {}
        assert config["output_audio_transcription"] == {}
        await live.send_audio_chunk(b"pcm-input")
        await live.end_audio_turn()
        events = [event async for event in live.receive_events()]

    assert session.sent[0]["audio"]["data"] == b"pcm-input"
    assert session.sent[1] == {"audio_stream_end": True}
    assert [event.event_type for event in events] == [
        "input_interim",
        "input_final",
        "output_transcript",
        "text",
        "audio",
        "turn_complete",
    ]
    audio_event = next(event for event in events if event.event_type == "audio")
    assert audio_event.audio == b"pcm-output"
    assert audio_event.mime_type == "audio/pcm;rate=24000"
    assert client.context.exited is True


def test_gemini_38_live_restricts_regions_to_documented_multi_regions():
    with pytest.raises(ValueError, match="us or eu multi-region"):
        GoogleGemini38Live(
            project_id="dang-test-123",
            region="global",
            client=FakeLiveClient(FakeLiveSession()),
        )



@pytest.mark.asyncio
async def test_gemini_38_tts_uses_auto_language_detection_when_language_is_unspecified():
    seen = {}

    async def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "candidates": [{
                    "finishReason": "STOP",
                    "content": {
                        "parts": [{
                            "inlineData": {
                                "mimeType": "audio/wav",
                                "data": base64.b64encode(b"RIFF-wav").decode(),
                            }
                        }]
                    },
                }]
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = GoogleGeminiEnterpriseTTS(
        project_id="dang-test-123",
        region="eu",
        token_source=TokenSource(),
        client=client,
    )
    request = SpeechSynthesisRequest(
        text="Guten Morgen, こんにちは",
        voice_name="Kore",
    )
    await provider.synthesize(request)
    assert request.language == "auto"
    speech_config = seen["body"]["generationConfig"]["speechConfig"]
    assert "languageCode" not in speech_config
    await client.aclose()


@pytest.mark.asyncio
async def test_gemini_38_tts_rejects_sample_rate_override():
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={})
    ))
    provider = GoogleGeminiEnterpriseTTS(
        project_id="dang-test-123",
        region="eu",
        token_source=TokenSource(),
        client=client,
    )
    with pytest.raises(ValueError, match="sample-rate override"):
        await provider.synthesize(
            SpeechSynthesisRequest(
                text="Hello",
                language="en-US",
                voice_name="Kore",
                sample_rate_hz=16000,
            )
        )
    await client.aclose()


@pytest.mark.asyncio
async def test_legacy_cloud_tts_requires_explicit_language():
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"audioContent": "YXVkaW8="})
    ))
    provider = GoogleGeminiTextToSpeech(
        project_id="dang-test-123",
        region="eu",
        token_source=TokenSource(),
        client=client,
    )
    with pytest.raises(ValueError, match="explicit BCP-47"):
        await provider.synthesize(
            SpeechSynthesisRequest(
                text="Hello",
                voice_name="Kore",
                model_id="gemini-2.5-flash-tts",
            )
        )
    await client.aclose()
