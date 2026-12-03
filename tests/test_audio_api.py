import asyncio
import base64
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from dang.app import create_app
from dang.audio.contracts import (
    AudioAnalysis,
    AudioTranscription,
    LiveModelEvent,
    SpeechSynthesisResult,
    TranscriptSegment,
)
from dang.audio.runtime import AudioRuntime
from dang.integrations.supabase_identity import (
    AuthenticatedOrganizationUser,
    IdentityAuthorizationError,
)


class IdentityFake:
    def __init__(self, *, error=None, role="manager"):
        self.error = error
        self.role = role
        self.calls = []

    async def authenticate(self, *, access_token, organization_id):
        self.calls.append((access_token, organization_id))
        if self.error:
            raise self.error
        return AuthenticatedOrganizationUser(
            user_id=uuid4(),
            organization_id=organization_id,
            role=self.role,
        )


class TranscriberFake:
    def __init__(self):
        self.calls = []

    async def transcribe(self, audio):
        self.calls.append(audio)
        return AudioTranscription(
            text="Hallo zusammen.",
            language="de-DE",
            segments=(
                TranscriptSegment(
                    text="Hallo zusammen.",
                    language="de-DE",
                    start_seconds=0.1,
                    end_seconds=0.8,
                    speaker_id="speaker_1",
                ),
            ),
            provider_id="google-agent-platform",
            model_id="gemini-3.5-transcribe",
        )


class TTSFake:
    def __init__(self):
        self.calls = []

    async def synthesize(self, request):
        self.calls.append(request)
        mime_type = {
            "LINEAR16": "audio/wav",
            "PCM": "audio/l16",
            "ALAW": "audio/alaw",
            "MULAW": "audio/mulaw",
        }.get(request.audio_encoding)
        if mime_type is None:
            raise ValueError("Unsupported fake TTS encoding")
        return SpeechSynthesisResult(
            audio=b"RIFF-audio" if mime_type == "audio/wav" else b"audio-data",
            mime_type=mime_type,
            provider_id="google-agent-platform",
            model_id=request.model_id,
            sample_rate_hz=request.sample_rate_hz or 24000,
        )


class UnderstandingFake:
    def __init__(self):
        self.calls = []

    async def analyze(self, audio, prompt):
        self.calls.append((audio, prompt))
        return AudioAnalysis(
            text="The speaker asks for a stock count.",
            provider_id="gemini",
            model_id="gemini-3.8-flash",
        )


def build_audio_client(*, identity=None, understanding=True, max_upload_bytes=1024):
    transcriber = TranscriberFake()
    tts = TTSFake()
    audio_understanding = UnderstandingFake() if understanding else None
    runtime = AudioRuntime(
        transcriber=transcriber,
        live_transcriber=object(),
        live_audio=object(),
        enterprise_tts=tts,
        legacy_tts=tts,
        understanding=audio_understanding,
        tts_model_id="gemini-3.8-flash-tts",
        max_upload_bytes=max_upload_bytes,
        developer_api=tts,
    )
    identity_provider = identity or IdentityFake()
    client = TestClient(
        create_app(
            supabase_client=object(),
            audio_runtime=runtime,
            identity_provider=identity_provider,
        )
    )
    return client, identity_provider, runtime, transcriber, tts, audio_understanding


def test_transcription_endpoint_authenticates_tenant_and_preserves_auto_language():
    client, identity, _, transcriber, _, _ = build_audio_client()
    organization_id = uuid4()
    response = client.post(
        f"/v1/audio/transcriptions?organization_id={organization_id}&word_timestamps=true&diarization=true",
        content=b"wav-data",
        headers={
            "Authorization": "Bearer verified-token",
            "Content-Type": "audio/wav",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["text"] == "Hallo zusammen."
    assert body["language"] == "de-DE"
    assert body["segments"][0]["speaker_id"] == "speaker_1"
    assert body["model_id"] == "gemini-3.5-transcribe"
    assert identity.calls == [("verified-token", organization_id)]
    assert transcriber.calls[0].language == "auto"
    assert transcriber.calls[0].enable_word_timestamps is True
    assert transcriber.calls[0].enable_speaker_diarization is True


def test_audio_endpoints_reject_members_without_active_tenant_membership():
    identity = IdentityFake(error=IdentityAuthorizationError("not a member"))
    client, _, _, transcriber, _, _ = build_audio_client(identity=identity)
    response = client.post(
        f"/v1/audio/transcriptions?organization_id={uuid4()}",
        content=b"wav-data",
        headers={
            "Authorization": "Bearer user-token",
            "Content-Type": "audio/wav",
        },
    )
    assert response.status_code == 403
    assert transcriber.calls == []


def test_transcription_endpoint_enforces_upload_and_mime_limits():
    client, _, _, transcriber, _, _ = build_audio_client(max_upload_bytes=1024)
    oversized = client.post(
        f"/v1/audio/transcriptions?organization_id={uuid4()}",
        content=b"x" * 1025,
        headers={
            "Authorization": "Bearer user-token",
            "Content-Type": "audio/wav",
        },
    )
    assert oversized.status_code == 413

    invalid_mime = client.post(
        f"/v1/audio/transcriptions?organization_id={uuid4()}",
        content=b"audio",
        headers={
            "Authorization": "Bearer user-token",
            "Content-Type": "application/x-unknown",
        },
    )
    assert invalid_mime.status_code == 422
    assert transcriber.calls == []


def test_speech_endpoint_returns_binary_audio_and_provider_metadata():
    client, identity, _, _, tts, _ = build_audio_client()
    organization_id = uuid4()
    response = client.post(
        "/v1/audio/speech",
        headers={"Authorization": "Bearer verified-token"},
        json={
            "organization_id": str(organization_id),
            "text": "Guten Morgen",
            "language": "de-DE",
            "voice_name": "Kore",
            "style_prompt": "Warm and natural",
        },
    )
    assert response.status_code == 200
    assert response.content == b"RIFF-audio"
    assert response.headers["content-type"] == "audio/wav"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-dang-audio-model"] == "gemini-3.8-flash-tts"
    assert tts.calls[0].language == "de-DE"
    assert identity.calls == [("verified-token", organization_id)]


@pytest.mark.parametrize(
    ("encoding", "sample_rate", "expected_content_type"),
    [
        ("LINEAR16", 16000, "audio/wav"),
        ("PCM", 24000, "audio/l16"),
        ("ALAW", 8000, "audio/alaw"),
        ("MULAW", 8000, "audio/mulaw"),
    ],
)
def test_speech_endpoint_preserves_supported_output_encoding(
    encoding, sample_rate, expected_content_type
):
    client, _, _, _, tts, _ = build_audio_client()
    response = client.post(
        "/v1/audio/speech",
        headers={"Authorization": "Bearer verified-token"},
        json={
            "organization_id": str(uuid4()),
            "text": "DANG audio format test",
            "audio_encoding": encoding,
            "sample_rate_hz": sample_rate,
        },
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == expected_content_type
    assert tts.calls[0].audio_encoding == encoding
    assert tts.calls[0].sample_rate_hz == sample_rate


def test_speech_endpoint_rejects_unsupported_gemini_output_encoding():
    client, _, _, _, tts, _ = build_audio_client()
    response = client.post(
        "/v1/audio/speech",
        headers={"Authorization": "Bearer verified-token"},
        json={
            "organization_id": str(uuid4()),
            "text": "DANG audio format test",
            "audio_encoding": "MP3",
        },
    )
    assert response.status_code == 422
    assert len(tts.calls) == 1
    assert tts.calls[0].audio_encoding == "MP3"


def test_speech_endpoint_rejects_non_google_or_unenabled_models():
    client, _, _, _, tts, _ = build_audio_client()
    response = client.post(
        "/v1/audio/speech",
        headers={"Authorization": "Bearer verified-token"},
        json={
            "organization_id": str(uuid4()),
            "text": "Hello",
            "language": "en-US",
            "model_id": "other-provider-tts",
        },
    )
    assert response.status_code == 422
    assert tts.calls == []


def test_audio_understanding_endpoint_requires_google_gemini_key_configuration():
    client, _, _, _, _, understanding = build_audio_client(understanding=False)
    response = client.post(
        f"/v1/audio/understanding?organization_id={uuid4()}&prompt=Describe%20the%20speech",
        content=b"wav-data",
        headers={
            "Authorization": "Bearer verified-token",
            "Content-Type": "audio/wav",
        },
    )
    assert response.status_code == 503
    assert understanding is None


def test_viewer_role_cannot_submit_audio_or_synthesize_speech():
    identity = IdentityFake(role="viewer")
    client, _, _, transcriber, tts, understanding = build_audio_client(identity=identity)
    organization_id = uuid4()
    headers = {
        "Authorization": "Bearer verified-token",
        "Content-Type": "audio/wav",
    }
    transcription = client.post(
        f"/v1/audio/transcriptions?organization_id={organization_id}",
        content=b"wav-data",
        headers=headers,
    )
    synthesis = client.post(
        "/v1/audio/speech",
        headers={"Authorization": "Bearer verified-token"},
        json={
            "organization_id": str(organization_id),
            "text": "Hello",
            "language": "en-US",
        },
    )
    understanding_response = client.post(
        f"/v1/audio/understanding?organization_id={organization_id}&prompt=Summarize",
        content=b"wav-data",
        headers=headers,
    )
    assert transcription.status_code == 403
    assert synthesis.status_code == 403
    assert understanding_response.status_code == 403
    assert transcriber.calls == []
    assert tts.calls == []
    assert understanding.calls == []


def test_audio_endpoints_are_disabled_by_default():
    client = TestClient(create_app(supabase_client=object()))
    response = client.post(
        f"/v1/audio/transcriptions?organization_id={uuid4()}",
        content=b"wav-data",
        headers={
            "Authorization": "Bearer user-token",
            "Content-Type": "audio/wav",
        },
    )
    assert response.status_code == 503



def test_speech_endpoint_defaults_to_auto_language_for_multilingual_text():
    client, _, _, _, tts, _ = build_audio_client()
    response = client.post(
        "/v1/audio/speech",
        headers={"Authorization": "Bearer verified-token"},
        json={
            "organization_id": str(uuid4()),
            "text": "Good morning, こんにちは",
        },
    )
    assert response.status_code == 200
    assert tts.calls[0].language == "auto"


class LiveSessionFake:
    def __init__(self):
        self.received = asyncio.Event()
        self.audio_chunks = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return None

    async def send_audio_chunk(self, data, *, sample_rate_hz=16000):
        self.audio_chunks.append((data, sample_rate_hz))
        self.received.set()

    async def end_audio_turn(self):
        return None

    async def receive_events(self):
        await self.received.wait()
        yield LiveModelEvent(
            event_type="input_final",
            text="سلام",
            language="fa-IR",
        )


class LiveAudioFake:
    def __init__(self):
        self.session = LiveSessionFake()

    def connect(self):
        return self.session


def test_live_websocket_authenticates_tenant_and_streams_pcm_without_persistence():
    identity = IdentityFake(role="operator")
    transcriber = TranscriberFake()
    tts = TTSFake()
    live_audio = LiveAudioFake()
    runtime = AudioRuntime(
        transcriber=transcriber,
        live_transcriber=object(),
        live_audio=live_audio,
        enterprise_tts=tts,
        legacy_tts=tts,
        understanding=None,
        tts_model_id="gemini-3.8-flash-lite-tts",
    )
    client = TestClient(
        create_app(
            supabase_client=object(),
            audio_runtime=runtime,
            identity_provider=identity,
        )
    )
    organization_id = uuid4()
    with client.websocket_connect(
        f"/v1/audio/live?organization_id={organization_id}",
        headers={"Authorization": "Bearer verified-token"},
    ) as websocket:
        websocket.send_json(
            {
                "type": "audio_chunk",
                "data": base64.b64encode(b"pcm-frame").decode("ascii"),
                "sample_rate_hz": 16000,
            }
        )
        event = websocket.receive_json()
        assert event["type"] == "input_final"
        assert event["text"] == "سلام"
        assert event["language"] == "fa-IR"
        websocket.send_json({"type": "close"})

    assert identity.calls == [("verified-token", organization_id)]
    assert live_audio.session.audio_chunks == [(b"pcm-frame", 16000)]


def test_live_websocket_rejects_viewer_role_before_accepting_session():
    identity = IdentityFake(role="viewer")
    client, _, _, _, _, _ = build_audio_client(identity=identity)
    organization_id = uuid4()
    try:
        with client.websocket_connect(
            f"/v1/audio/live?organization_id={organization_id}",
            headers={"Authorization": "Bearer verified-token"},
        ):
            raise AssertionError("Viewer must not be allowed into live audio")
    except WebSocketDisconnect as exc:
        assert exc.code == 4403
    assert identity.calls == [("verified-token", organization_id)]
