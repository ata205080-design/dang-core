from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from dang.billing.contracts import SubscriptionStatus, VerifiedProviderEvent
from dang.billing.google_play_rtdn import GooglePlayRtdnNotification
from dang.billing.google_play_rtdn_processor import GooglePlayRtdnProcessor


class FakeVerifier:
    def __init__(self, event):
        self.event = event
        self.calls = []

    async def verify_subscription(self, **kwargs):
        self.calls.append(kwargs)
        return self.event


class FakeDatabase:
    def __init__(self):
        self.calls = []

    async def rpc(self, name, payload, *, access_token=None):
        self.calls.append((name, payload, access_token))
        return [{"subscription_id": str(uuid4())}]


@pytest.mark.asyncio
async def test_rtdn_reverifies_state_and_applies_without_persisting_raw_token():
    token = "sensitive-purchase-token"
    expiry = datetime.now(UTC) + timedelta(days=21)
    event = VerifiedProviderEvent(
        provider="google_play",
        event_id="purchase-event:state-digest",
        event_type="subscription_active",
        organization_id=uuid4(),
        subscription_status=SubscriptionStatus.ACTIVE,
        current_period_end=expiry,
        provider_subscription_id="play-subscription:token-digest",
    )
    verifier = FakeVerifier(event)
    database = FakeDatabase()
    processor = GooglePlayRtdnProcessor(
        package_name="com.example.dingdang",
        verifier=verifier,
        client=database,
    )
    notification = GooglePlayRtdnNotification(
        message_id="pubsub-1",
        package_name="com.example.dingdang",
        purchase_token=token,
        subscription_id="dingdang.monthly",
        notification_type=2,
        publish_time=None,
    )

    await processor(notification)

    assert verifier.calls == [{
        "organization_id": __import__("uuid").UUID(int=0),
        "package_name": "com.example.dingdang",
        "product_id": "dingdang.monthly",
        "purchase_token": token,
    }]
    name, payload, access_token = database.calls[0]
    assert name == "apply_google_play_rtdn"
    assert payload["p_provider_subscription_id"] == event.provider_subscription_id
    assert payload["p_provider_event_id"] == event.event_id
    assert payload["p_product_id"] == "dingdang.monthly"
    assert access_token is None
    assert token not in repr(payload)


@pytest.mark.asyncio
async def test_rtdn_processor_rejects_unexpected_package_before_google_or_database():
    verifier = FakeVerifier(None)
    database = FakeDatabase()
    processor = GooglePlayRtdnProcessor(
        package_name="com.example.dingdang",
        verifier=verifier,
        client=database,
    )
    notification = GooglePlayRtdnNotification(
        message_id="pubsub-2",
        package_name="com.attacker.app",
        purchase_token="opaque-token",
        subscription_id="dingdang.monthly",
        notification_type=2,
        publish_time=None,
    )

    with pytest.raises(ValueError, match="package"):
        await processor(notification)
    assert verifier.calls == []
    assert database.calls == []
