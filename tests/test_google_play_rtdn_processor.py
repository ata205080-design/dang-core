from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from dang.billing.contracts import GooglePlayLineItem, SubscriptionStatus, VerifiedProviderEvent
from dang.billing.google_play import (
    google_play_obfuscated_account_id,
    google_play_provider_subscription_id,
    google_play_purchase_token_fingerprint,
)
from dang.billing.google_play_rtdn import GooglePlayRtdnNotification
from dang.billing.google_play_rtdn_processor import GooglePlayRtdnProcessor


class FakeVerifier:
    def __init__(self, event):
        self.event = event
        self.calls = []

    async def verify_subscription(self, **kwargs):
        self.calls.append(kwargs)
        return self.event

    async def acknowledge_subscription(self, **kwargs):
        self.acknowledgements = getattr(self, "acknowledgements", [])
        self.acknowledgements.append(kwargs)


class FakeDatabase:
    def __init__(self, organization_id=None):
        self.calls = []
        self.organization_id = organization_id
    async def rpc(self, name, payload, *, access_token=None):
        self.calls.append((name, payload, access_token))
        if name == "resolve_google_play_subscription_binding":
            return str(self.organization_id) if self.organization_id is not None else None
        return [{"subscription_id": str(uuid4())}]


def make_notification(
    *, message_id="pubsub-1", notification_type=2,
    purchase_token="sensitive-purchase-token",
):
    return GooglePlayRtdnNotification(
        message_id=message_id,
        package_name="com.example.dingdang",
        purchase_token=purchase_token,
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
async def test_rtdn_rejects_unlinked_purchase_without_verified_predecessor():
    verifier = FakeVerifier(make_event(datetime.now(UTC) + timedelta(days=10)))
    database = FakeDatabase()
    processor = GooglePlayRtdnProcessor(
        package_name="com.example.dingdang", verifier=verifier, client=database,
    )

    with pytest.raises(ValueError, match="unique verified predecessor"):
        await processor(make_notification())

    assert verifier.calls[0]["organization_id"] is None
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



@pytest.mark.asyncio
async def test_rtdn_resolves_verified_predecessor_and_stages_deferred_successor_atomically():
    organization_id = uuid4()
    predecessor_token = "previous-sensitive-token"
    successor_token = "new-sensitive-token"
    expiry = datetime.now(UTC) + timedelta(days=14)
    predecessor_fingerprint = google_play_purchase_token_fingerprint(
        "com.example.dingdang", predecessor_token
    )
    successor_fingerprint = google_play_purchase_token_fingerprint(
        "com.example.dingdang", successor_token
    )
    event = VerifiedProviderEvent(
        provider="google_play",
        event_id="verified-replacement-event",
        event_type="subscription_active",
        organization_id=None,
        subscription_status=SubscriptionStatus.ACTIVE,
        current_period_end=expiry,
        provider_subscription_id=google_play_provider_subscription_id(
            "com.example.dingdang", "dingdang.monthly", successor_token
        ),
        product_id="dingdang.monthly",
        linked_purchase_token=predecessor_token,
        obfuscated_external_account_id=google_play_obfuscated_account_id(organization_id),
        line_items=(
            GooglePlayLineItem(
                product_id="dingdang.monthly",
                expiry_time=expiry,
                deferred_replacement_product_id="dingdang.pro",
            ),
            GooglePlayLineItem(
                product_id="dingdang.pro",
                expiry_time=None,
                replacement_product_id="dingdang.monthly",
                replacement_mode="DEFERRED",
            ),
        ),
    )

    class ReplacementDatabase(FakeDatabase):
        async def rpc(self, name, payload, *, access_token=None):
            self.calls.append((name, payload, access_token))
            if name == "resolve_google_play_subscription_binding":
                return None
            if name == "resolve_google_play_token_predecessor":
                assert payload["p_provider_token_fingerprint"] == predecessor_fingerprint
                return [{
                    "organization_id": str(organization_id),
                    "subscription_id": str(uuid4()),
                    "product_id": "dingdang.monthly",
                    "subscription_status": "active",
                    "current_period_end": expiry.isoformat(),
                }]
            if name == "apply_google_play_subscription_replacement":
                return [{
                    "subscription_id": str(uuid4()),
                    "predecessor_subscription_id": str(uuid4()),
                    "subscription_status": "pending",
                    "was_replayed": False,
                }]
            raise AssertionError(f"Unexpected RPC: {name}")

    verifier = FakeVerifier(event)
    database = ReplacementDatabase()
    processor = GooglePlayRtdnProcessor(
        package_name="com.example.dingdang", verifier=verifier, client=database,
    )

    await processor(make_notification(
        message_id="pubsub-deferred-replacement",
        notification_type=4,
        purchase_token=successor_token,
    ))

    assert verifier.calls == [{
        "organization_id": None,
        "package_name": "com.example.dingdang",
        "product_id": "dingdang.monthly",
        "purchase_token": successor_token,
    }]
    name, payload, access_token = database.calls[-1]
    assert name == "apply_google_play_subscription_replacement"
    assert payload["p_organization_id"] == str(organization_id)
    assert payload["p_successor_product_id"] == "dingdang.pro"
    assert payload["p_successor_status"] == "pending"
    assert payload["p_is_deferred"] is True
    assert payload["p_successor_token_fingerprint"] == successor_fingerprint
    assert predecessor_token not in repr(payload)
    assert successor_token not in repr(payload)
    assert access_token is None
    assert verifier.acknowledgements == [{
        "product_id": "dingdang.pro",
        "purchase_token": successor_token,
    }]


@pytest.mark.asyncio
@pytest.mark.parametrize("ambiguous", [False, True])
async def test_rtdn_replacement_rejects_account_mismatch_and_ambiguous_predecessor(ambiguous):
    organization_id = uuid4()
    predecessor_token = "known-predecessor-token"
    other_predecessor_token = "different-predecessor-token"
    successor_token = "replacement-successor-token"
    expiry = datetime.now(UTC) + timedelta(days=12)
    predecessor_fingerprint = google_play_purchase_token_fingerprint(
        "com.example.dingdang", predecessor_token
    )
    verified = make_event(expiry)
    verified = __import__("dataclasses").replace(
        verified,
        organization_id=None,
        linked_purchase_token=predecessor_token,
        expired_purchase_token=other_predecessor_token if ambiguous else None,
        obfuscated_external_account_id=(
            "wrong-account-id" if not ambiguous
            else google_play_obfuscated_account_id(organization_id)
        ),
        line_items=(
            GooglePlayLineItem(
                product_id="dingdang.monthly",
                expiry_time=expiry,
            ),
        ),
    )

    class ReplacementDatabase(FakeDatabase):
        async def rpc(self, name, payload, *, access_token=None):
            self.calls.append((name, payload, access_token))
            if name == "resolve_google_play_subscription_binding":
                return None
            if name == "resolve_google_play_token_predecessor":
                assert payload["p_provider_token_fingerprint"] == predecessor_fingerprint
                return [{
                    "organization_id": str(organization_id),
                    "current_period_end": expiry.isoformat(),
                }]
            raise AssertionError(f"Unexpected RPC: {name}")

    verifier = FakeVerifier(verified)
    database = ReplacementDatabase()
    processor = GooglePlayRtdnProcessor(
        package_name="com.example.dingdang", verifier=verifier, client=database,
    )

    expected_error = "unique verified predecessor" if ambiguous else "account does not match"
    with pytest.raises(ValueError, match=expected_error):
        await processor(make_notification(
            message_id="pubsub-invalid-replacement",
            purchase_token=successor_token,
        ))

    assert not any(
        name == "apply_google_play_subscription_replacement"
        for name, _, _ in database.calls
    )


@pytest.mark.asyncio
async def test_rtdn_resolves_out_of_app_resubscribe_from_expired_purchase_token():
    organization_id = uuid4()
    expired_token = "expired-out-of-app-token"
    successor_token = "new-out-of-app-token"
    expiry = datetime.now(UTC) + timedelta(days=30)
    expired_fingerprint = google_play_purchase_token_fingerprint(
        "com.example.dingdang", expired_token
    )
    event = replace(
        make_event(expiry),
        organization_id=None,
        linked_purchase_token=None,
        expired_purchase_token=expired_token,
        obfuscated_external_account_id=None,
        expired_obfuscated_external_account_id=google_play_obfuscated_account_id(
            organization_id
        ),
        line_items=(
            GooglePlayLineItem(
                product_id="dingdang.monthly",
                expiry_time=expiry,
            ),
        ),
    )

    class OutOfAppDatabase(FakeDatabase):
        async def rpc(self, name, payload, *, access_token=None):
            self.calls.append((name, payload, access_token))
            if name == "resolve_google_play_subscription_binding":
                return None
            if name == "resolve_google_play_token_predecessor":
                assert payload["p_provider_token_fingerprint"] == expired_fingerprint
                return [{
                    "organization_id": str(organization_id),
                    "current_period_end": (
                        datetime.now(UTC) - timedelta(days=2)
                    ).isoformat(),
                }]
            if name == "apply_google_play_subscription_replacement":
                return [{
                    "subscription_id": str(uuid4()),
                    "predecessor_subscription_id": str(uuid4()),
                    "subscription_status": "active",
                    "was_replayed": False,
                }]
            raise AssertionError(f"Unexpected RPC: {name}")

    verifier = FakeVerifier(event)
    database = OutOfAppDatabase()
    processor = GooglePlayRtdnProcessor(
        package_name="com.example.dingdang", verifier=verifier, client=database,
    )

    await processor(make_notification(
        message_id="pubsub-out-of-app-resubscribe",
        purchase_token=successor_token,
    ))

    assert verifier.calls[0]["organization_id"] is None
    replacement_name, replacement_payload, _ = database.calls[-1]
    assert replacement_name == "apply_google_play_subscription_replacement"
    assert replacement_payload["p_organization_id"] == str(organization_id)
    assert replacement_payload["p_is_deferred"] is False
    assert replacement_payload["p_successor_status"] == "active"
    assert expired_token not in repr(replacement_payload)
    assert successor_token not in repr(replacement_payload)
    assert verifier.acknowledgements == [{
        "product_id": "dingdang.monthly",
        "purchase_token": successor_token,
    }]

@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("verified_status", "cancel_at_period_end", "expected_status", "expected_cancel"),
    [
        (SubscriptionStatus.GRACE_PERIOD, False, "grace_period", False),
        (SubscriptionStatus.PAST_DUE, False, "past_due", False),
        (SubscriptionStatus.SUSPENDED, False, "suspended", False),
        (SubscriptionStatus.ACTIVE, False, "active", False),
        # Google reports SUBSCRIPTION_STATE_CANCELED as active entitlement
        # until expiry; cancellation must not revoke access prematurely.
        (SubscriptionStatus.ACTIVE, True, "active", True),
    ],
)
async def test_rtdn_applies_verified_grace_hold_pause_recovery_and_cancel_states(
    verified_status, cancel_at_period_end, expected_status, expected_cancel
):
    event = replace(
        make_event(datetime.now(UTC) + timedelta(days=20)),
        subscription_status=verified_status,
        cancel_at_period_end=cancel_at_period_end,
    )
    verifier = FakeVerifier(event)
    database = FakeDatabase(event.organization_id)
    processor = GooglePlayRtdnProcessor(
        package_name="com.example.dingdang", verifier=verifier, client=database,
    )

    await processor(make_notification(
        message_id=f"pubsub-lifecycle-{verified_status}-{cancel_at_period_end}",
        notification_type=10,
    ))

    _, payload, _ = database.calls[1]
    assert payload["p_subscription_status"] == expected_status
    assert payload["p_cancel_at_period_end"] is expected_cancel
