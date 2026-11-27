import base64
import json

import httpx
import pytest

from dang.app import create_app
from dang.billing.google_play_rtdn import GooglePlayRtdnReceiver
from dang.billing.google_play_rtdn_api import MAX_PUBSUB_BODY_BYTES


def _envelope():
    data = {
        "version": "1.0",
        "packageName": "com.example.dingdang",
        "subscriptionNotification": {
            "version": "1",
            "notificationType": 2,
            "purchaseToken": "opaque-token",
            "subscriptionId": "dingdang_monthly",
        },
    }
    return {
        "message": {
            "messageId": "pubsub-message-1",
            "data": base64.b64encode(json.dumps(data).encode()).decode(),
        }
    }


def _app(*, processor=None):
    class SupabaseRpcFake:
        async def rpc(self, function_name, payload, *, access_token=None):
            return []

    class IdentityFake:
        async def authenticate(self, **kwargs):
            raise AssertionError("Pub/Sub webhook must not use user identity")

    app = create_app(
        supabase_client=SupabaseRpcFake(),
        identity_provider=IdentityFake(),
    )
    app.state.google_play_rtdn_receiver = GooglePlayRtdnReceiver(
        audience="https://api.example.test/v1/billing/google-play/notifications",
        expected_service_account_email="pubsub@example.iam.gserviceaccount.com",
        token_verifier=lambda token, audience, email: {
            "iss": "https://accounts.google.com",
            "aud": audience,
            "email": email,
            "email_verified": True,
        },
    )
    if processor is not None:
        app.state.google_play_rtdn_processor = processor
    return app


@pytest.mark.asyncio
async def test_rtdn_endpoint_authenticates_and_hands_off_before_acknowledging():
    seen = []

    async def processor(notification):
        seen.append(notification)

    app = _app(processor=processor)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/v1/billing/google-play/notifications",
            headers={"Authorization": "Bearer signed-pubsub-token"},
            json=_envelope(),
        )

    assert response.status_code == 204
    assert len(seen) == 1
    assert seen[0].message_id == "pubsub-message-1"
    assert seen[0].purchase_token == "opaque-token"


@pytest.mark.asyncio
async def test_rtdn_endpoint_rejects_invalid_oidc_token():
    app = _app()
    app.state.google_play_rtdn_receiver = GooglePlayRtdnReceiver(
        audience="https://api.example.test/v1/billing/google-play/notifications",
        expected_service_account_email="pubsub@example.iam.gserviceaccount.com",
        token_verifier=lambda *_: {
            "iss": "https://accounts.google.com",
            "aud": "https://api.example.test/v1/billing/google-play/notifications",
            "email": "attacker@example.com",
            "email_verified": True,
        },
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/v1/billing/google-play/notifications",
            headers={"Authorization": "Bearer signed-pubsub-token"},
            json=_envelope(),
        )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_rtdn_endpoint_returns_retryable_error_when_processor_missing():
    app = _app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/v1/billing/google-play/notifications",
            headers={"Authorization": "Bearer signed-pubsub-token"},
            json=_envelope(),
        )
    assert response.status_code == 503
    assert "processor is not configured" in response.json()["detail"]


@pytest.mark.asyncio
async def test_rtdn_endpoint_returns_retryable_error_when_processor_fails():
    async def processor(notification):
        raise RuntimeError("temporary dependency failure")

    app = _app(processor=processor)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/v1/billing/google-play/notifications",
            headers={"Authorization": "Bearer signed-pubsub-token"},
            json=_envelope(),
        )
    assert response.status_code == 503


@pytest.mark.asyncio
async def test_rtdn_endpoint_rejects_oversized_request():
    app = _app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/v1/billing/google-play/notifications",
            headers={"Authorization": "Bearer signed-pubsub-token"},
            content=b"x" * (128 * 1024 + 1),
        )
    assert response.status_code == 413

class OversizedChunkStream(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b"x" * MAX_PUBSUB_BODY_BYTES
        yield b"x"

    async def aclose(self):
        return None


@pytest.mark.asyncio
async def test_rtdn_endpoint_rejects_oversized_chunked_body_without_content_length():
    app = _app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        request = client.build_request(
            "POST",
            "/v1/billing/google-play/notifications",
            headers={"Authorization": "Bearer signed-pubsub-token"},
            content=OversizedChunkStream(),
        )
        assert "content-length" not in request.headers
        response = await client.send(request)

    assert response.status_code == 413
