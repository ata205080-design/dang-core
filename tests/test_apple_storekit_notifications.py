from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from dang.billing.apple_storekit import ApplePurchaseVerificationRejectedError
from dang.billing.apple_storekit_notifications import AppleStoreNotificationProcessor
from dang.billing.apple_storekit_service import AppleSubscriptionUnavailableError
from dang.billing.contracts import SubscriptionStatus, VerifiedProviderEvent


class VerifierFake:
    def __init__(self, notification_type, event=None, transaction=None):
        self.notification_type = notification_type
        self.event = event
        self.transaction = transaction or SimpleNamespace(originalTransactionId="2000000123450000")
        self.notification_calls = []
        self.transaction_calls = []

    async def verify_notification(self, signed_payload):
        self.notification_calls.append(signed_payload)
        return (
            SimpleNamespace(rawNotificationType=self.notification_type),
            ("signed.transaction.jws", self.transaction),
        )

    async def verify_subscription(self, *, organization_id, signed_transaction_jws):
        self.transaction_calls.append((organization_id, signed_transaction_jws))
        return self.event


class ClientFake:
    def __init__(self, binding):
        self.binding = binding
        self.calls = []

    async def rpc(self, name, payload):
        self.calls.append((name, payload))
        return self.binding


class SubscriptionFake:
    def __init__(self):
        self.events = []

    async def apply_verified_notification_event(self, *, event):
        self.events.append(event)


def make_event(organization_id, status=SubscriptionStatus.ACTIVE):
    return VerifiedProviderEvent(
        provider="apple_iap",
        event_id="apple-transaction:2000000123456789",
        event_type="storekit_transaction_verified",
        organization_id=organization_id,
        subscription_status=status,
        current_period_end=datetime.now(UTC) + timedelta(days=30),
        provider_subscription_id="apple-subscription:2000000123450000",
        cancel_at_period_end=False,
        purchase_acknowledged=True,
        product_id="dang.pro.monthly",
    )


@pytest.mark.asyncio
async def test_notification_processor_verifies_binding_and_applies_renewal():
    organization_id = uuid4()
    verifier = VerifierFake("DID_RENEW", make_event(organization_id))
    client = ClientFake(str(organization_id))
    subscriptions = SubscriptionFake()
    processor = AppleStoreNotificationProcessor(
        verifier=verifier,
        subscriptions=subscriptions,
        client=client,
    )

    result = await processor("signed.notification.jws")

    assert result == {"result": "processed"}
    assert verifier.notification_calls == ["signed.notification.jws"]
    assert verifier.transaction_calls == [(organization_id, "signed.transaction.jws")]
    assert client.calls == [(
        "resolve_apple_subscription_binding",
        {"p_provider_subscription_id": "apple-subscription:2000000123450000"},
    )]
    assert subscriptions.events[0].organization_id == organization_id


@pytest.mark.asyncio
async def test_notification_processor_handles_test_and_ignores_non_entitlement_events():
    organization_id = uuid4()
    client = ClientFake(str(organization_id))
    subscriptions = SubscriptionFake()
    for notification_type, expected in (
        ("TEST", "test_notification"),
        ("DID_CHANGE_RENEWAL_STATUS", "ignored_notification"),
    ):
        processor = AppleStoreNotificationProcessor(
            verifier=VerifierFake(notification_type),
            subscriptions=subscriptions,
            client=client,
        )
        assert await processor("signed.notification.jws") == {"result": expected}

    assert client.calls == []
    assert subscriptions.events == []


@pytest.mark.asyncio
async def test_notification_processor_rejects_transaction_status_conflicts():
    organization_id = uuid4()
    processor = AppleStoreNotificationProcessor(
        verifier=VerifierFake("REFUND", make_event(organization_id, SubscriptionStatus.ACTIVE)),
        subscriptions=SubscriptionFake(),
        client=ClientFake(str(organization_id)),
    )
    with pytest.raises(ApplePurchaseVerificationRejectedError, match="conflicts"):
        await processor("signed.notification.jws")


@pytest.mark.asyncio
async def test_notification_processor_retries_when_subscription_binding_is_missing():
    organization_id = uuid4()
    processor = AppleStoreNotificationProcessor(
        verifier=VerifierFake("DID_RENEW", make_event(organization_id)),
        subscriptions=SubscriptionFake(),
        client=ClientFake(None),
    )
    with pytest.raises(AppleSubscriptionUnavailableError, match="not linked"):
        await processor("signed.notification.jws")
