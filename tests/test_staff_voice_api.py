import io
import wave
from uuid import uuid4

import pytest

from dang.audio.runtime import StaffVoiceRuntime
from dang.app import create_app
from dang.audio.contracts import AudioTranscription, SpeechSynthesisResult
from dang.integrations.supabase_identity import AuthenticatedOrganizationUser, IdentityAuthorizationError
from test_agent_api import AgentCoreFake, IdentityFake, make_client


def wav_bytes():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as file:
        file.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        file.writeframes(b"\0\0" * 800)
    return buf.getvalue()


class AudioFake:
    def __init__(self, fail_tts=False):
        self.input = []
        self.output = []
        self.fail_tts = fail_tts

    async def transcribe(self, audio):
        self.input.append(audio)
        return AudioTranscription("موجودی رو بررسی کن", "fa", (), "fake", "test")

    async def synthesize(self, request):
        self.output.append(request)
        if self.fail_tts:
            raise TimeoutError
        return SpeechSynthesisResult(wav_bytes(), "audio/wav", "fake", "test")


@pytest.mark.parametrize("fail_tts", [False, True])
async def test_voice_turn_runs_same_staff_core_and_returns_text_even_without_tts(fail_tts):
    org, actor, request_id = uuid4(), uuid4(), uuid4()
    identity = IdentityFake(AuthenticatedOrganizationUser(actor, org, "operator"))
    core = AgentCoreFake()
    audio = AudioFake(fail_tts=fail_tts)
    app = create_app(
        supabase_client=object(), identity_provider=identity, agent_core=core,
        staff_voice=StaffVoiceRuntime(audio, audio),
    )
    async with await make_client(app) as client:
        response = await client.post(
            "/v1/voice/turn", params={"organization_id": str(org), "request_id": str(request_id)},
            headers={"Authorization": "Bearer token", "Content-Type": "audio/wav"},
            content=wav_bytes(),
        )
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.json()["turn"]["response"] == "Done"
    assert (response.json()["audio"] is None) is fail_tts
    assert len(core.calls) == len(audio.output) == len(audio.input) == 1
    assert core.calls[0]["context"].request_id == request_id
    assert core.calls[0]["context"].user_id == actor


@pytest.mark.parametrize(("role", "denied", "payload", "expected"), [
    ("operator", True, b"", 403),
    ("viewer", False, b"", 403),
    ("operator", False, b"broken", 422),
])
async def test_invalid_identity_and_audio_never_invoke_provider(role, denied, payload, expected):
    org = uuid4()
    audio = AudioFake()
    core = AgentCoreFake()
    identity = IdentityFake(
        AuthenticatedOrganizationUser(uuid4(), org, role),
        error=IdentityAuthorizationError("denied") if denied else None,
    )
    app = create_app(
        supabase_client=object(), agent_core=core, identity_provider=identity,
        staff_voice=StaffVoiceRuntime(audio),
    )
    async with await make_client(app) as client:
        response = await client.post(
            "/v1/voice/turn", params={"organization_id": str(org), "request_id": str(uuid4())},
            headers={"Authorization": "Bearer token", "Content-Type": "audio/wav"},
            content=payload,
        )
    assert response.status_code == expected
    assert not audio.input and not core.calls
