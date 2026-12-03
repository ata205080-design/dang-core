import base64
import sys
import types as pytypes
from types import SimpleNamespace

import pytest

from dang.audio.contracts import SpeechSynthesisRequest
from dang.audio.developer_api import GeminiDeveloperAPI


@pytest.mark.asyncio
async def test_gemini_developer_tts_uses_v1beta_interactions_and_decodes_wav(monkeypatch):
    seen = {}

    class FakeHttpOptions:
        def __init__(self, **kwargs):
            seen["http_options"] = kwargs

    class FakeRetryOptions:
        def __init__(self, **kwargs):
            seen["retry_options"] = kwargs

    class FakeInteractions:
        async def create(self, **kwargs):
            seen["interaction"] = kwargs
            return SimpleNamespace(
                output_audio=SimpleNamespace(
                    data=base64.b64encode(b"RIFF-test-wav").decode("ascii")
                )
            )

    class FakeClient:
        def __init__(self, **kwargs):
            seen["client"] = kwargs
            self.aio = SimpleNamespace(interactions=FakeInteractions())

        def close(self):
            return None

    fake_genai = SimpleNamespace(Client=FakeClient)
    fake_google = pytypes.ModuleType("google")
    fake_google.genai = fake_genai
    fake_google_genai = pytypes.ModuleType("google.genai")
    fake_google_genai.types = SimpleNamespace(
        HttpOptions=FakeHttpOptions,
        HttpRetryOptions=FakeRetryOptions,
    )
    monkeypatch.setitem(sys.modules, "google", fake_google)
    monkeypatch.setitem(sys.modules, "google.genai", fake_google_genai)

    provider = GeminiDeveloperAPI(
        api_key="test-key",
        stt_model="gemini-3.8-flash",
        tts_model="gemini-3.8-flash-tts",
    )
    result = await provider.synthesize(
        SpeechSynthesisRequest(
            text="Hello from DANG",
            language="auto",
            voice_name="Kore",
            style_prompt="Warm and natural",
            model_id="gemini-3.8-flash-tts",
        )
    )

    assert seen["client"]["api_key"] == "test-key"
    assert seen["http_options"]["api_version"] == "v1beta"
    assert seen["http_options"]["timeout"] == 90_000
    assert seen["retry_options"]["attempts"] == 1
    call = seen["interaction"]
    assert call["model"] == "gemini-3.8-flash-tts"
    assert call["input"][0]["type"] == "user_input"
    item = call["input"][0]["content"][0]
    assert item["text"] == "Hello from DANG"
    assert item["annotations"] == [{
        "type": "speech_metadata",
        "style": "Warm and natural",
    }]
    assert call["response_format"] == {"type": "audio"}
    assert call["generation_config"]["speech_config"] == [{"voice": "Kore"}]
    assert result.audio == b"RIFF-test-wav"
    assert result.mime_type == "audio/wav"



@pytest.mark.asyncio
async def test_gemini_developer_tts_rejects_unsupported_output_contract(monkeypatch):
    class FakeClient:
        def __init__(self, **kwargs):
            self.aio = SimpleNamespace(interactions=SimpleNamespace(create=None))

    fake_google = pytypes.ModuleType("google")
    fake_google.genai = SimpleNamespace(Client=FakeClient)
    fake_google_genai = pytypes.ModuleType("google.genai")
    fake_google_genai.types = SimpleNamespace(
        HttpOptions=lambda **kwargs: kwargs,
        HttpRetryOptions=lambda **kwargs: kwargs,
    )
    monkeypatch.setitem(sys.modules, "google", fake_google)
    monkeypatch.setitem(sys.modules, "google.genai", fake_google_genai)

    provider = GeminiDeveloperAPI(
        api_key="test-key",
        stt_model="gemini-3.8-flash",
        tts_model="gemini-3.8-flash-tts",
    )
    with pytest.raises(ValueError, match="LINEAR16 WAV"):
        await provider.synthesize(
            SpeechSynthesisRequest(
                text="Hello",
                model_id="gemini-3.8-flash-tts",
                audio_encoding="MP3",
            )
        )
    with pytest.raises(ValueError, match="24000 Hz"):
        await provider.synthesize(
            SpeechSynthesisRequest(
                text="Hello",
                model_id="gemini-3.8-flash-tts",
                sample_rate_hz=16000,
            )
        )
