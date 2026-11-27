import base64
import json

import pytest

from dang.billing.google_play_rtdn import (
    GooglePlayRtdnReceiver,
    RtdnAuthenticationError,
    RtdnPayloadError,
)


def _envelope(*, notification=None, message_id="message-123"):
    data = {
        "version": "1.0",
        "packageName": "com.example.dingdang",
        "subscriptionNotification": notification or {
            "version": "1",
            "notificationType": 2,
            "purchaseToken": "opaque-token",
            "subscriptionId": "dingdang_monthly",
        },
    }
    encoded = base64.b64encode(json.dumps(data).encode()).decode()
    return {
        "message": {
            "messageId": message_id,
            "publishTime": "2026-11-27T10:00:00Z",
            "data": encoded,
        },
        "subscription": "projects/example/subscriptions/dingdang-rtdn",
    }


def test_rtdn_authentication_requires_expected_google_service_account_and_audience():
    def verifier(token, audience, expected_email):
        assert token == "signed-token"
        assert audience == "https://api.example.com/webhooks/google-play"
        assert expected_email == "pubsub@example.iam.gserviceaccount.com"
        return {
            "iss": "https://accounts.google.com",
            "aud": audience,
            "email": expected_email,
            "email_verified": True,
        }

    receiver = GooglePlayRtdnReceiver(
        audience="https://api.example.com/webhooks/google-play",
        expected_service_account_email="pubsub@example.iam.gserviceaccount.com",
        token_verifier=verifier,
    )
    receiver.authenticate("Bearer signed-token")


@pytest.mark.parametrize(
    "authorization",
    [None, "", "Basic token", "Bearer ", "Bearer token with-spaces"],
)
def test_rtdn_authentication_rejects_malformed_authorization(authorization):
    receiver = GooglePlayRtdnReceiver(
        audience="https://api.example.com/webhooks/google-play",
        expected_service_account_email="pubsub@example.iam.gserviceaccount.com",
        token_verifier=lambda *_: {},
    )
    with pytest.raises(RtdnAuthenticationError):
        receiver.authenticate(authorization)


def test_rtdn_authentication_rejects_wrong_service_account():
    receiver = GooglePlayRtdnReceiver(
        audience="https://api.example.com/webhooks/google-play",
        expected_service_account_email="pubsub@example.iam.gserviceaccount.com",
        token_verifier=lambda *_: {
            "aud": "https://api.example.com/webhooks/google-play",
            "email": "attacker@example.com",
            "email_verified": True,
        },
    )
    with pytest.raises(RtdnAuthenticationError):
        receiver.authenticate("Bearer signed-token")


def test_rtdn_decodes_notification_without_exposing_token_in_event_id():
    notification = GooglePlayRtdnReceiver.decode(_envelope())
    assert notification.message_id == "message-123"
    assert notification.package_name == "com.example.dingdang"
    assert notification.purchase_token == "opaque-token"
    assert notification.subscription_id == "dingdang_monthly"
    assert notification.notification_type == 2


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"message": {}},
        {"message": {"messageId": "x", "data": "not-base64!"}},
        {
            "message": {
                "messageId": "x",
                "data": base64.b64encode(b"[]").decode(),
            }
        },
        {
            "message": {
                "messageId": "x",
                "data": base64.b64encode(
                    json.dumps({"packageName": "x"}).encode()
                ).decode(),
            }
        },
    ],
)
def test_rtdn_rejects_malformed_envelopes(payload):
    with pytest.raises(RtdnPayloadError):
        GooglePlayRtdnReceiver.decode(payload)


def test_rtdn_rejects_invalid_notification_fields():
    receiver_payload = _envelope(
        notification={
            "notificationType": True,
            "purchaseToken": "opaque-token",
            "subscriptionId": "dingdang_monthly",
        }
    )
    with pytest.raises(RtdnPayloadError):
        GooglePlayRtdnReceiver.decode(receiver_payload)

@pytest.mark.parametrize(
    "claims",
    [
        {"iss": "https://attacker.example", "aud": "https://api.example.com/webhooks/google-play", "email": "pubsub@example.iam.gserviceaccount.com", "email_verified": True},
        {"iss": "https://accounts.google.com", "aud": "https://api.example.com/webhooks/google-play", "email": "pubsub@example.iam.gserviceaccount.com", "email_verified": False},
        {"iss": "https://accounts.google.com", "aud": "https://api.example.com/webhooks/google-play", "email": "pubsub@example.iam.gserviceaccount.com"},
    ],
)
def test_rtdn_rejects_untrusted_issuer_or_unverified_service_account_claims(claims):
    receiver = GooglePlayRtdnReceiver(
        audience="https://api.example.com/webhooks/google-play",
        expected_service_account_email="pubsub@example.iam.gserviceaccount.com",
        token_verifier=lambda *_: claims,
    )
    with pytest.raises(RtdnAuthenticationError):
        receiver.authenticate("Bearer signed-token")

