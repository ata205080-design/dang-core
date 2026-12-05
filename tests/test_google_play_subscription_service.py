from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from dang.billing.contracts import SubscriptionStatus, VerifiedProviderEvent
from dang.billing.google_play import (
    PurchaseVerificationRejectedError,
    google_play_purchase_token_fingerprint,
)
from dang.billing.google_play_service import (
    GooglePlaySubscriptionService,
    GooglePlaySubscriptionUnavailableError,
)


class FakeVerifier:
    def __init__(self, event):
        self.event = event
        self.calls = []
        self.acknowledgements = []
        self.ack_error = None

    async def verify_subscription(self, **kwargs):
        self.calls.append(kwargs)
        return self.event

    async def acknowledge_subscription(self, **kwargs):
        self.acknowledgements.append(kwargs)
        if self.ack_error:
            raise self.ack_error


class FakeSupabase:
    def __init__(self, result=None, error=None):
        self.result = result or [{
            "subscription_id": str(uuid4()),
            "plan_id": str(uuid4()),
            "subscription_status": "active",
            "current_period_end": "2026-12-27T00:00:00+00:00",
            "cancel_at_period_end": True,
            "was_replayed": False,
        }]
        self.error = error
        self.calls = []

    async def rpc(self, function_name, payload, *, access_token=None):
        self.calls.append((function_name, payload, access_token))
        if self.error:
            raise self.error
        return self.result


@pytest.mark.asyncio
async def test_verified_purchase_is_atomically_attached_without_persisting_raw_token():
    organization_id = uuid4()
    token = "sensitive-google-purchase-token"
    expiry = datetime.now(UTC) + timedelta(days=30)
    event = VerifiedProviderEvent(
        provider="google_play",
        event_id="purchase-event:sha256-event-digest",
        event_type="subscription_active",
        organization_id=organization_id,
        subscription_status=SubscriptionStatus.ACTIVE,
        current_period_end=expiry,
        provider_subscription_id="play-subscription:sha256-token-digest",
        cancel_at_period_end=True,
    )
    verifier = FakeVerifier(event)
    database = FakeSupabase()
    service = GooglePlaySubscriptionService(client=database, verifier=verifier)

    result = await service.activate(
        organization_id=organization_id,
        package_name="com.example.dingdang",
        product_id="dingdang.monthly",
        purchase_token=token,
        access_token="user-access-token",
    )

    assert result["status"] == "active"
    assert result["cancel_at_period_end"] is True
    assert result["was_replayed"] is False
    assert verifier.calls == [{
        "organization_id": organization_id,
        "package_name": "com.example.dingdang",
        "product_id": "dingdang.monthly",
        "purchase_token": token,
    }]
    function_name, payload, access_token = database.calls[0]
    assert function_name == "apply_google_play_subscription"
    assert payload["p_provider_subscription_id"] == event.provider_subscription_id
    assert payload["p_provider_event_id"] == event.event_id
    assert payload["p_product_id"] == "dingdang.monthly"
    assert payload["p_organization_id"] == str(organization_id)
    assert payload["p_cancel_at_period_end"] is True
    assert payload["p_provider_token_fingerprint"] == google_play_purchase_token_fingerprint(
        "com.example.dingdang", token
    )
    assert access_token is None
    assert token not in repr(payload)
    assert verifier.acknowledgements == [{
        "product_id": "dingdang.monthly",
        "purchase_token": token,
    }]


@pytest.mark.asyncio
async def test_purchase_activation_rejects_untrusted_verifier_without_expiry():
    organization_id = uuid4()
    event = VerifiedProviderEvent(
        provider="google_play",
        event_id="purchase-event:digest",
        event_type="subscription_active",
        organization_id=organization_id,
        subscription_status=SubscriptionStatus.ACTIVE,
        provider_subscription_id="play-subscription:digest",
    )
    database = FakeSupabase()
    service = GooglePlaySubscriptionService(client=database, verifier=FakeVerifier(event))

    with pytest.raises(PurchaseVerificationRejectedError, match="timezone-aware expiry"):
        await service.activate(
            organization_id=organization_id,
            package_name="com.example.dingdang",
            product_id="dingdang.monthly",
            purchase_token="opaque-token",
            access_token="user-access-token",
        )
    assert database.calls == []


@pytest.mark.asyncio
async def test_acknowledgement_failure_is_retryable_after_entitlement_persistence():
    organization_id = uuid4()
    event = VerifiedProviderEvent(
        provider="google_play",
        event_id="purchase-event:ack-retry",
        event_type="subscription_active",
        organization_id=organization_id,
        subscription_status=SubscriptionStatus.ACTIVE,
        current_period_end=datetime.now(UTC) + timedelta(days=30),
        provider_subscription_id="play-subscription:ack-retry",
        cancel_at_period_end=True,
        purchase_acknowledged=False,
    )
    verifier = FakeVerifier(event)
    verifier.ack_error = RuntimeError("temporary Play outage")
    database = FakeSupabase()
    service = GooglePlaySubscriptionService(client=database, verifier=verifier)

    with pytest.raises(GooglePlaySubscriptionUnavailableError, match="acknowledgement is pending"):
        await service.activate(
            organization_id=organization_id,
            package_name="com.example.dingdang",
            product_id="dingdang.monthly",
            purchase_token="sensitive-google-purchase-token",
            access_token="user-access-token",
        )

    assert len(database.calls) == 1
    assert len(verifier.acknowledgements) == 1


@pytest.mark.asyncio
async def test_already_acknowledged_purchase_skips_google_acknowledgement():
    organization_id = uuid4()
    event = VerifiedProviderEvent(
        provider="google_play",
        event_id="purchase-event:already-acked",
        event_type="subscription_active",
        organization_id=organization_id,
        subscription_status=SubscriptionStatus.ACTIVE,
        current_period_end=datetime.now(UTC) + timedelta(days=30),
        provider_subscription_id="play-subscription:already-acked",
        cancel_at_period_end=True,
        purchase_acknowledged=True,
    )
    verifier = FakeVerifier(event)
    database = FakeSupabase()
    service = GooglePlaySubscriptionService(client=database, verifier=verifier)

    result = await service.activate(
        organization_id=organization_id,
        package_name="com.example.dingdang",
        product_id="dingdang.monthly",
        purchase_token="sensitive-google-purchase-token",
        access_token="user-access-token",
    )

    assert result["status"] == "active"
    assert verifier.acknowledgements == []


@pytest.mark.asyncio
async def test_pending_purchase_is_persisted_without_acknowledgement():
    organization_id = uuid4()
    expiry = datetime.now(UTC) + timedelta(days=30)
    event = VerifiedProviderEvent(
        provider="google_play",
        event_id="purchase-event:pending",
        event_type="subscription_pending",
        organization_id=organization_id,
        subscription_status=SubscriptionStatus.PENDING,
        current_period_end=expiry,
        provider_subscription_id="play-subscription:pending",
        purchase_acknowledged=False,
    )
    verifier = FakeVerifier(event)
    database = FakeSupabase(result=[{
        "subscription_id": str(uuid4()),
        "plan_id": str(uuid4()),
        "subscription_status": "pending",
        "current_period_end": expiry.isoformat(),
        "cancel_at_period_end": False,
        "was_replayed": False,
    }])
    service = GooglePlaySubscriptionService(client=database, verifier=verifier)

    result = await service.activate(
        organization_id=organization_id,
        package_name="com.example.dingdang",
        product_id="dingdang.monthly",
        purchase_token="pending-google-purchase-token",
        access_token="user-access-token",
    )

    assert result["status"] == "pending"
    assert database.calls
    assert verifier.acknowledgements == []


@pytest.mark.asyncio
async def test_purchase_activation_requires_authenticated_user_token():
    organization_id = uuid4()
    event = VerifiedProviderEvent(
        provider="google_play",
        event_id="purchase-event:digest",
        event_type="subscription_active",
        organization_id=organization_id,
        subscription_status=SubscriptionStatus.ACTIVE,
        current_period_end=datetime.now(UTC) + timedelta(days=30),
        provider_subscription_id="play-subscription:digest",
    )
    database = FakeSupabase()
    service = GooglePlaySubscriptionService(client=database, verifier=FakeVerifier(event))

    with pytest.raises(ValueError, match="verified user access token"):
        await service.activate(
            organization_id=organization_id,
            package_name="com.example.dingdang",
            product_id="dingdang.monthly",
            purchase_token="opaque-token",
            access_token="",
        )
    assert database.calls == []
