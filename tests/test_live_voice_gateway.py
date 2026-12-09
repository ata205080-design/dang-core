import asyncio
import base64
import json
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from dang.app import create_app
from dang.audio.live_gateway import LiveCapacityError, LiveGateway
from dang.integrations.supabase_identity import AuthenticatedOrganizationUser
from test_agent_api import IdentityFake


class FakeProvider:
    def __init__(self):
        self.connections = 0
        self.sent = []

    @asynccontextmanager
    async def open(self):
        self.connections += 1
        self.queue = asyncio.Queue()
        yield self

    async def send(self, raw):
        sent = json.loads(raw)
        self.sent.append(sent)
        if "setup" in sent:
            await self.queue.put({"setupComplete": {}})
        elif sent["realtimeInput"].get("audio"):
            data = sent["realtimeInput"]["audio"]["data"]
            await self.queue.put({"serverContent": {"modelTurn": {"parts": [
                {"text": "not forwarded"},
                {"inlineData": {"mimeType": "audio/pcm;rate=24000", "data": data}},
            ]}}})

    async def recv(self):
        return json.dumps(await self.queue.get())


@pytest.mark.parametrize(("mode", "target", "model"), [
    ("conversation", "", "gemini-4-live"),
    ("conversation_3_8", "", "gemini-3.8-live"),
    ("translation", "&target_language=ar", "gemini-4-live-translate"),
])
def test_staff_socket_streams_bounded_pcm_to_selected_model(mode, target, model):
    org = uuid4()
    fake = FakeProvider()
    provider = IdentityFake(AuthenticatedOrganizationUser(uuid4(), org, "operator"))
    gateway = LiveGateway(fake.open, allowed_orgs=frozenset({org}))
    app = create_app(supabase_client=object(), identity_provider=provider, live_gateway=gateway)
    audio = b"\0\1" * 640
    path = f"/v1/voice/live?organization_id={org}&mode={mode}&consent=voice-v1{target}"
    with TestClient(app) as client:
        with client.websocket_connect(path, headers={"Authorization": "Bearer staff.token"}) as ws:
            assert ws.receive_json() == {"type": "ready", "sample_rate_hz": 24000}
            ws.send_bytes(audio)
            assert ws.receive_bytes() == audio
            ws.send_text("end")
            ws.send_bytes(audio)
            assert ws.receive_bytes() == audio
    assert provider.calls == [("staff.token", org)]
    assert fake.sent[0]["setup"]["model"] == "models/" + model
    assert "tools" not in fake.sent[0]["setup"]
    assert fake.sent[2] == {"realtimeInput": {"audioStreamEnd": True}}
    assert base64.b64decode(fake.sent[1]["realtimeInput"]["audio"]["data"]) == audio
    with gateway.reserve(org):
        pass


@pytest.mark.parametrize(("role", "consent", "token", "mode", "same_org"), [
    ("viewer", True, True, "conversation", True),
    ("operator", False, True, "conversation", True),
    ("operator", True, False, "conversation", True),
    ("operator", True, True, "unlisted", True),
    ("operator", True, True, "conversation", False),
])
def test_socket_refuses_unapproved_access_before_opening_provider(role, consent, token, mode, same_org):
    org = uuid4()
    fake = FakeProvider()
    provider = IdentityFake(AuthenticatedOrganizationUser(uuid4(), org if same_org else uuid4(), role))
    app = create_app(supabase_client=object(), identity_provider=provider, live_gateway=LiveGateway(fake.open, allowed_orgs=frozenset({org})))
    path = f"/v1/voice/live?organization_id={org}&mode={mode}"
    if consent:
        path += "&consent=voice-v1"
    with TestClient(app) as client, pytest.raises(WebSocketDisconnect) as error, client.websocket_connect(
        path, headers={"Authorization": "Bearer token"} if token else {},
    ):
        pytest.fail("unapproved live session unexpectedly accepted")
    assert error.value.code == 1008 and fake.connections == 0


def test_bad_pcm_closes_without_forwarding_or_opening_tools():
    org = uuid4()
    fake = FakeProvider()
    provider = IdentityFake(AuthenticatedOrganizationUser(uuid4(), org, "operator"))
    app = create_app(supabase_client=object(), identity_provider=provider, live_gateway=LiveGateway(fake.open, allowed_orgs=frozenset({org})))
    path = f"/v1/voice/live?organization_id={org}&mode=conversation&consent=voice-v1"
    with TestClient(app) as client:
        with client.websocket_connect(path, headers={"Authorization": "Bearer token"}) as ws:
            assert ws.receive_json()["type"] == "ready"
            ws.send_bytes(b"\0")
            with pytest.raises(WebSocketDisconnect) as error:
                ws.receive_bytes()
    assert error.value.code == 1008 and len(fake.sent) == 1


def test_capacity_is_per_org_and_releases_on_failure():
    org = uuid4()
    gateway = LiveGateway(FakeProvider().open, allowed_orgs=frozenset({org}))
    with pytest.raises(ValueError), gateway.reserve(org):
        with pytest.raises(LiveCapacityError), gateway.reserve(org):
            pytest.fail("Concurrent session unexpectedly admitted")
        raise ValueError
    with gateway.reserve(org):
        pass
