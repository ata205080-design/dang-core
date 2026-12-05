from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from dang.billing.apple_storekit_service import AppleStoreKitSubscriptionService
from dang.billing.contracts import SubscriptionStatus, VerifiedProviderEvent


class VerifierFake:
    def __init__(self, event):
        self.event = event
        self.calls = []

    async def verify_subscription(self, **kwargs):
        self.calls.append(kwargs)
        return self.event


class SupabaseFake:
    def __init__(self, result=None, error=None):
        self.result = result or [{
            "subscription_id": str(uuid4()),
            "plan_id": str(uuid4()),
            "subscription_status": "active",
            "current_period_end": (datetime.now(UTC) + timedelta(days=30)).isoformat(),
            "cancel_at_period_end": False,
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
async def test_apple_subscription_persists_verified_state_and_only_jws_digest():
    organization_id = uuid4()
    jws = "header.sensitive-payload.signature"
    expiry = datetime.now(UTC) + timedelta(days=30)
    event = VerifiedProviderEvent(
        provider="apple_iap",
        event_id="apple-transaction:2000000123456789",
        event_type="subscription_active",
        organization_id=organization_id,
        subscription_status=SubscriptionStatus.ACTIVE,
        current_period_end=expiry,
        provider_event_at=datetime.now(UTC),
        provider_subscription_id="apple-subscription:2000000123450000",
        product_id="dang.pro.monthly",
    )
    verifier = VerifierFake(event)
    database = SupabaseFake()
    service = AppleStoreKitSubscriptionService(client=database, verifier=verifier)

    result = await service.activate(
        organization_id=organization_id,
        signed_transaction_jws=jws,
        access_token="verified-user-token",
    )

    assert result["status"] == "active"
    assert result["was_replayed"] is False
    assert verifier.calls == [{
        "organization_id": organization_id,
        "signed_transaction_jws": jws,
    }]
    function_name, payload, access_token = database.calls[0]
    assert function_name == "apply_apple_subscription"
    assert payload["p_product_id"] == "dang.pro.monthly"
    assert payload["p_provider_subscription_id"] == event.provider_subscription_id
    assert payload["p_provider_event_id"] == event.event_id
    assert payload["p_organization_id"] == str(organization_id)
    assert payload["p_payload_digest"] != jws
    assert len(payload["p_payload_digest"]) == 64
    assert jws not in repr(payload)
    # User credentials authenticate the API request; only the trusted
    # service-role client may invoke the entitlement persistence RPC.
    assert access_token is None


@pytest.mark.asyncio
async def test_apple_subscription_requires_verified_user_token():
    organization_id = uuid4()
    event = VerifiedProviderEvent(
        provider="apple_iap",
        event_id="apple-transaction:1",
        event_type="subscription_active",
        organization_id=organization_id,
        subscription_status=SubscriptionStatus.ACTIVE,
        current_period_end=datetime.now(UTC) + timedelta(days=30),
        provider_event_at=datetime.now(UTC),
        provider_subscription_id="apple-subscription:1",
        product_id="dang.pro.monthly",
    )
    service = AppleStoreKitSubscriptionService(
        client=SupabaseFake(),
        verifier=VerifierFake(event),
    )
    with pytest.raises(ValueError, match="verified user access token"):
        await service.activate(
            organization_id=organization_id,
            signed_transaction_jws="header.payload.signature",
            access_token="",
        )


@pytest.mark.asyncio
async def test_same_apple_transaction_digest_does_not_change_when_time_derived_status_changes():
    organization_id = uuid4()
    expiry = datetime.now(UTC) - timedelta(seconds=1)
    common = {
        "provider": "apple_iap",
        "event_id": "apple-transaction:2000000123456789",
        "event_type": "storekit_transaction_verified",
        "organization_id": organization_id,
        "current_period_end": expiry,
        "provider_event_at": datetime(2026, 12, 5, tzinfo=UTC),
        "provider_subscription_id": "apple-subscription:2000000123450000",
        "product_id": "dang.pro.monthly",
    }
    active_event = VerifiedProviderEvent(
        **common,
        subscription_status=SubscriptionStatus.ACTIVE,
    )
    expired_event = VerifiedProviderEvent(
        **common,
        subscription_status=SubscriptionStatus.EXPIRED,
    )
    first_database = SupabaseFake()
    second_database = SupabaseFake()
    await AppleStoreKitSubscriptionService(
        client=first_database,
        verifier=VerifierFake(active_event),
    ).activate(
        organization_id=organization_id,
        signed_transaction_jws="header.payload.signature",
        access_token="verified-user-token",
    )
    await AppleStoreKitSubscriptionService(
        client=second_database,
        verifier=VerifierFake(expired_event),
    ).activate(
        organization_id=organization_id,
        signed_transaction_jws="header.payload.signature",
        access_token="verified-user-token",
    )

    assert first_database.calls[0][1]["p_payload_digest"] == second_database.calls[0][1]["p_payload_digest"]
