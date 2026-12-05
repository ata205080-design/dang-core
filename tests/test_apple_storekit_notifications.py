from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from uuid import uuid4

import pytest

from dang.billing.apple_storekit import ApplePurchaseVerificationRejectedError
from dang.billing.apple_storekit_notifications import AppleStoreNotificationProcessor
from dang.billing.apple_storekit_service import AppleSubscriptionUnavailableError
from dang.billing.contracts import SubscriptionStatus, VerifiedProviderEvent


_DEFAULT_RENEWAL_INFO = object()


class VerifierFake:
    def __init__(
        self, notification_type, event=None, transaction=None,
        renewal_info=_DEFAULT_RENEWAL_INFO,
        apple_status=1,
    ):
        self.notification_type = notification_type
        self.apple_status = apple_status
        self.event = event
        self.transaction = transaction or SimpleNamespace(originalTransactionId="2000000123450000")
        if renewal_info is _DEFAULT_RENEWAL_INFO:
            self.renewal_info = SimpleNamespace(
                autoRenewStatus=1,
                originalTransactionId="2000000123450000",
                signedDate=int(dt.datetime(2026, 12, 5, tzinfo=dt.UTC).timestamp() * 1000),
            )
        elif renewal_info is None:
            self.renewal_info = None
        else:
            renewal_values = vars(renewal_info).copy()
            renewal_values.setdefault("originalTransactionId", "2000000123450000")
            self.renewal_info = SimpleNamespace(**renewal_values)
        self.notification_calls = []
        self.transaction_calls = []

    async def verify_notification(self, signed_payload):
        self.notification_calls.append(signed_payload)
        return (
            SimpleNamespace(
                rawNotificationType=self.notification_type,
                notificationUUID="A1B2C3D4-E5F6-4789-ABCD-0123456789AB",
                signedDate=int(dt.datetime(2026, 12, 5, tzinfo=dt.UTC).timestamp() * 1000),
            ),
            ("signed.transaction.jws", self.transaction),
            self.renewal_info,
            self.apple_status,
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
        current_period_end=dt.datetime.now(dt.UTC) + dt.timedelta(days=30),
        provider_event_at=dt.datetime.now(dt.UTC),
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
    assert subscriptions.events[0].event_id == "apple-notification:A1B2C3D4-E5F6-4789-ABCD-0123456789AB"
    assert subscriptions.events[0].provider_event_at == dt.datetime(2026, 12, 5, tzinfo=dt.UTC)


@pytest.mark.asyncio
async def test_notification_processor_handles_test_and_ignores_non_entitlement_events():
    organization_id = uuid4()
    client = ClientFake(str(organization_id))
    subscriptions = SubscriptionFake()
    for notification_type, expected in (
        ("TEST", "test_notification"),
        ("DID_CHANGE_RENEWAL_STATUS", "rejected_without_renewal_info"),
    ):
        processor = AppleStoreNotificationProcessor(
            verifier=VerifierFake(
                notification_type,
                renewal_info=None if notification_type == "DID_CHANGE_RENEWAL_STATUS" else _DEFAULT_RENEWAL_INFO,
            ),
            subscriptions=subscriptions,
            client=client,
        )
        if expected == "rejected_without_renewal_info":
            with pytest.raises(ApplePurchaseVerificationRejectedError, match="renewal information"):
                await processor("signed.notification.jws")
        else:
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


@pytest.mark.asyncio
@pytest.mark.parametrize(("auto_renew_status", "expected_cancel"), [(0, True), (1, False)])
async def test_notification_processor_persists_verified_auto_renew_preference(
    auto_renew_status, expected_cancel
):
    organization_id = uuid4()
    renewal_info = SimpleNamespace(
        autoRenewStatus=auto_renew_status,
        signedDate=int(dt.datetime.now(dt.UTC).timestamp() * 1000),
    )
    verifier = VerifierFake(
        "DID_CHANGE_RENEWAL_STATUS",
        make_event(organization_id),
        renewal_info=renewal_info,
    )
    subscriptions = SubscriptionFake()
    processor = AppleStoreNotificationProcessor(
        verifier=verifier,
        subscriptions=subscriptions,
        client=ClientFake(str(organization_id)),
    )

    assert await processor("signed.notification.jws") == {"result": "processed"}
    assert subscriptions.events[0].cancel_at_period_end is expected_cancel
    assert subscriptions.events[0].event_id == "apple-notification:A1B2C3D4-E5F6-4789-ABCD-0123456789AB"
    assert subscriptions.events[0].provider_event_at == dt.datetime(2026, 12, 5, tzinfo=dt.UTC)


@pytest.mark.asyncio
@pytest.mark.parametrize(("auto_renew_status", "expected_cancel"), [(0, True), (1, False)])
async def test_non_status_notification_keeps_verified_renewal_preference(
    auto_renew_status, expected_cancel
):
    organization_id = uuid4()
    verifier = VerifierFake(
        "DID_RENEW",
        make_event(organization_id),
        renewal_info=SimpleNamespace(autoRenewStatus=auto_renew_status),
    )
    subscriptions = SubscriptionFake()
    processor = AppleStoreNotificationProcessor(
        verifier=verifier,
        subscriptions=subscriptions,
        client=ClientFake(str(organization_id)),
    )

    assert await processor("signed.notification.jws") == {"result": "processed"}
    assert subscriptions.events[0].cancel_at_period_end is expected_cancel


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_status", [2, 0.0, "1", True])
async def test_notification_processor_rejects_invalid_verified_auto_renew_status(invalid_status):
    organization_id = uuid4()
    processor = AppleStoreNotificationProcessor(
        verifier=VerifierFake(
            "DID_CHANGE_RENEWAL_STATUS",
            make_event(organization_id),
            renewal_info=SimpleNamespace(
                autoRenewStatus=invalid_status,
                signedDate=int(dt.datetime.now(dt.UTC).timestamp() * 1000),
            ),
        ),
        subscriptions=SubscriptionFake(),
        client=ClientFake(str(organization_id)),
    )
    with pytest.raises(ApplePurchaseVerificationRejectedError, match="auto-renew status"):
        await processor("signed.notification.jws")


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_status", [True, 1.0, "1", 6])
async def test_notification_processor_rejects_invalid_verified_apple_subscription_status(invalid_status):
    organization_id = uuid4()
    subscriptions = SubscriptionFake()
    processor = AppleStoreNotificationProcessor(
        verifier=VerifierFake(
            "DID_RENEW",
            make_event(organization_id),
            apple_status=invalid_status,
        ),
        subscriptions=subscriptions,
        client=ClientFake(str(organization_id)),
    )

    with pytest.raises(ApplePurchaseVerificationRejectedError, match="missing verified status"):
        await processor("signed.notification.jws")

    assert subscriptions.events == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("notification_type", "apple_status", "expected_status"),
    [
        ("DID_FAIL_TO_RENEW", 3, SubscriptionStatus.PAST_DUE),
        ("DID_CHANGE_RENEWAL_PREF", 1, SubscriptionStatus.ACTIVE),
        ("DID_RECOVER", 1, SubscriptionStatus.ACTIVE),
        ("GRACE_PERIOD_EXPIRED", 3, SubscriptionStatus.PAST_DUE),
        ("EXPIRED", 2, SubscriptionStatus.EXPIRED),
        ("REFUND", 5, SubscriptionStatus.CANCELED),
        ("REVOKE", 5, SubscriptionStatus.CANCELED),
        ("REFUND_REVERSED", 1, SubscriptionStatus.ACTIVE),
        ("REFUND_REVERSED", 2, SubscriptionStatus.EXPIRED),
    ],
)
async def test_notification_processor_maps_signed_apple_lifecycle_status(
    notification_type, apple_status, expected_status
):
    organization_id = uuid4()
    subscriptions = SubscriptionFake()
    verifier = VerifierFake(
        notification_type,
        make_event(organization_id),
        apple_status=apple_status,
    )
    processor = AppleStoreNotificationProcessor(
        verifier=verifier,
        subscriptions=subscriptions,
        client=ClientFake(str(organization_id)),
    )

    assert await processor("signed.notification.jws") == {"result": "processed"}
    assert subscriptions.events[0].subscription_status == expected_status


@pytest.mark.asyncio
async def test_notification_processor_grace_period_uses_signed_grace_expiry():
    organization_id = uuid4()
    grace_expiry = dt.datetime.now(dt.UTC) + dt.timedelta(days=40)
    renewal_info = SimpleNamespace(
        autoRenewStatus=1,
        gracePeriodExpiresDate=int(grace_expiry.timestamp() * 1000),
    )
    subscriptions = SubscriptionFake()
    verifier = VerifierFake(
        "DID_FAIL_TO_RENEW",
        make_event(organization_id),
        renewal_info=renewal_info,
        apple_status=4,
    )
    processor = AppleStoreNotificationProcessor(
        verifier=verifier,
        subscriptions=subscriptions,
        client=ClientFake(str(organization_id)),
    )

    assert await processor("signed.notification.jws") == {"result": "processed"}
    assert subscriptions.events[0].subscription_status == SubscriptionStatus.GRACE_PERIOD
    assert abs((subscriptions.events[0].current_period_end - grace_expiry).total_seconds()) < 1


@pytest.mark.asyncio
async def test_notification_processor_rejects_mismatched_signed_apple_status():
    organization_id = uuid4()
    subscriptions = SubscriptionFake()
    processor = AppleStoreNotificationProcessor(
        verifier=VerifierFake(
            "DID_RENEW",
            make_event(organization_id),
            apple_status=3,
        ),
        subscriptions=subscriptions,
        client=ClientFake(str(organization_id)),
    )

    with pytest.raises(ApplePurchaseVerificationRejectedError, match="conflicts"):
        await processor("signed.notification.jws")


@pytest.mark.asyncio
async def test_grace_period_expired_keeps_signed_grace_expiry_as_period_end():
    organization_id = uuid4()
    grace_expiry = dt.datetime.now(dt.UTC) + dt.timedelta(days=40)
    renewal_info = SimpleNamespace(
        autoRenewStatus=1,
        gracePeriodExpiresDate=int(grace_expiry.timestamp() * 1000),
    )
    subscriptions = SubscriptionFake()
    processor = AppleStoreNotificationProcessor(
        verifier=VerifierFake(
            "GRACE_PERIOD_EXPIRED",
            make_event(organization_id),
            renewal_info=renewal_info,
            apple_status=3,
        ),
        subscriptions=subscriptions,
        client=ClientFake(str(organization_id)),
    )

    assert await processor("signed.notification.jws") == {"result": "processed"}
    assert subscriptions.events[0].subscription_status == SubscriptionStatus.PAST_DUE
    assert abs((subscriptions.events[0].current_period_end - grace_expiry).total_seconds()) < 1



@pytest.mark.asyncio
async def test_notification_processor_rejects_renewal_info_for_another_transaction():
    organization_id = uuid4()
    renewal_info = SimpleNamespace(
        autoRenewStatus=1,
        originalTransactionId="2000000999999999",
    )
    subscriptions = SubscriptionFake()
    processor = AppleStoreNotificationProcessor(
        verifier=VerifierFake(
            "DID_RENEW",
            make_event(organization_id),
            renewal_info=renewal_info,
        ),
        subscriptions=subscriptions,
        client=ClientFake(str(organization_id)),
    )

    with pytest.raises(
        ApplePurchaseVerificationRejectedError,
        match="does not match the signed transaction",
    ):
        await processor("signed.notification.jws")

    assert subscriptions.events == []
