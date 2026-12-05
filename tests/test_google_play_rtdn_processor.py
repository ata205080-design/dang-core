from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from dang.billing.contracts import SubscriptionStatus, VerifiedProviderEvent
from dang.billing.google_play import google_play_provider_subscription_id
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
    def __init__(self, organization_id=None):
        self.calls = []
        self.organization_id = organization_id
    async def rpc(self, name, payload, *, access_token=None):
        self.calls.append((name, payload, access_token))
        if name == "resolve_google_play_subscription_binding":
            return str(self.organization_id) if self.organization_id is not None else None
        return [{"subscription_id": str(uuid4())}]


def make_notification(*, message_id="pubsub-1", notification_type=2):
    return GooglePlayRtdnNotification(
        message_id=message_id,
        package_name="com.example.dingdang",
        purchase_token="sensitive-purchase-token",
        subscription_id="dingdang.monthly",
        notification_type=notification_type,
        publish_time="2026-11-27T10:00:00Z",
    )


def make_event(expiry):
    return VerifiedProviderEvent(
        provider="google_play",
        event_id="purchase-event:state-digest",
        event_type="subscription_active",
        organization_id=uuid4(),
        subscription_status=SubscriptionStatus.ACTIVE,
        current_period_end=expiry,
        provider_subscription_id=google_play_provider_subscription_id(
            "com.example.dingdang", "dingdang.monthly", "sensitive-purchase-token",
        ),
    )


@pytest.mark.asyncio
async def test_rtdn_reverifies_state_and_applies_without_persisting_raw_token():
    token = "sensitive-purchase-token"
    expiry = datetime.now(UTC) + timedelta(days=21)
    event = make_event(expiry)
    verifier = FakeVerifier(event)
    database = FakeDatabase(event.organization_id)
    processor = GooglePlayRtdnProcessor(
        package_name="com.example.dingdang", verifier=verifier, client=database,
    )
    await processor(make_notification())

    assert verifier.calls == [{
        "organization_id": event.organization_id,
        "package_name": "com.example.dingdang",
        "product_id": "dingdang.monthly",
        "purchase_token": token,
    }]
    lookup_name, lookup_payload, lookup_token = database.calls[0]
    assert lookup_name == "resolve_google_play_subscription_binding"
    assert lookup_payload == {
        "p_product_id": "dingdang.monthly",
        "p_provider_subscription_id": event.provider_subscription_id,
    }
    assert lookup_token is None
    name, payload, access_token = database.calls[1]
    assert name == "apply_google_play_rtdn"
    assert payload["p_provider_subscription_id"] == event.provider_subscription_id
    assert payload["p_provider_event_id"] == event.event_id
    assert payload["p_product_id"] == "dingdang.monthly"
    assert payload["p_subscription_status"] == "active"
    assert payload["p_event_published_at"] == "2026-11-27T10:00:00+00:00"
    assert access_token is None
    assert token not in repr(payload)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("notification_type", "expected_status"),
    [(12, "canceled"), (13, "expired")],
)
async def test_rtdn_revoke_and_expire_force_distinct_terminal_states_even_if_play_expiry_is_future(
    notification_type, expected_status
):
    event = make_event(datetime.now(UTC) + timedelta(days=60))
    verifier = FakeVerifier(event)
    database = FakeDatabase(event.organization_id)
    processor = GooglePlayRtdnProcessor(
        package_name="com.example.dingdang", verifier=verifier, client=database,
    )
    await processor(make_notification(
        message_id=f"pubsub-terminal-{notification_type}",
        notification_type=notification_type,
    ))
    _, payload, _ = database.calls[1]
    assert payload["p_subscription_status"] == expected_status
    assert payload["p_cancel_at_period_end"] is False
    assert payload["p_provider_event_id"] == f"rtdn-message:pubsub-terminal-{notification_type}"


@pytest.mark.asyncio
async def test_subscription_restarted_notification_keeps_verified_active_state():
    event = make_event(datetime.now(UTC) + timedelta(days=30))
    verifier = FakeVerifier(event)
    database = FakeDatabase(event.organization_id)
    processor = GooglePlayRtdnProcessor(
        package_name="com.example.dingdang", verifier=verifier, client=database,
    )

    await processor(make_notification(
        message_id="pubsub-subscription-restarted",
        notification_type=7,
    ))

    _, payload, _ = database.calls[1]
    assert payload["p_subscription_status"] == "active"
    assert payload["p_cancel_at_period_end"] is False
    assert payload["p_provider_event_id"] == event.event_id



@pytest.mark.asyncio
async def test_rtdn_rejects_unlinked_subscription_before_google_verification():
    verifier = FakeVerifier(None)
    database = FakeDatabase()
    processor = GooglePlayRtdnProcessor(
        package_name="com.example.dingdang", verifier=verifier, client=database,
    )

    with pytest.raises(ValueError, match="not linked"):
        await processor(make_notification())

    assert verifier.calls == []
    assert len(database.calls) == 1
    assert database.calls[0][0] == "resolve_google_play_subscription_binding"

@pytest.mark.asyncio
async def test_rtdn_processor_rejects_unexpected_package_before_google_or_database():
    verifier = FakeVerifier(None)
    database = FakeDatabase()
    processor = GooglePlayRtdnProcessor(
        package_name="com.example.dingdang", verifier=verifier, client=database,
    )
    notification = GooglePlayRtdnNotification(
        message_id="pubsub-2", package_name="com.attacker.app",
        purchase_token="opaque-token", subscription_id="dingdang.monthly",
        notification_type=2, publish_time="2026-11-27T10:00:00Z",
    )
    with pytest.raises(ValueError, match="package"):
        await processor(notification)
    assert verifier.calls == []
    assert database.calls == []
