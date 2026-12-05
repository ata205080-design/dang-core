from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest

from dang.billing.contracts import SubscriptionStatus
from dang.billing.google_play import (
    GooglePlayPurchaseVerifier,
    PurchaseVerificationRejectedError,
    PurchaseVerificationUnavailableError,
    google_play_obfuscated_account_id,
)


async def _token():
    return "test-access-token"


@pytest.mark.asyncio
async def test_google_play_verifier_checks_package_product_and_maps_active_state():
    organization_id = uuid4()
    requests = []

    async def handler(request):
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "externalAccountIdentifiers": {
                    "obfuscatedExternalAccountId": google_play_obfuscated_account_id(organization_id)
                },
                "subscriptionState": "SUBSCRIPTION_STATE_ACTIVE",
                "lineItems": [{
                    "productId": "dingdang_pro_monthly",
                    "expiryTime": (datetime.now(UTC) + timedelta(days=30)).isoformat(),
                }],
            },
        )

    verifier = GooglePlayPurchaseVerifier(
        package_name="com.example.dang",
        access_token_provider=_token,
        transport=httpx.MockTransport(handler),
    )
    result = await verifier.verify_subscription(
        organization_id=organization_id,
        package_name="com.example.dang",
        product_id="dingdang_pro_monthly",
        purchase_token="opaque-purchase-token",
    )
    assert result.organization_id == organization_id
    assert result.provider == "google_play"
    assert result.subscription_status == SubscriptionStatus.ACTIVE
    assert result.event_id.startswith("purchase-event:")
    assert result.provider_subscription_id.startswith("play-subscription:")
    assert "opaque-purchase-token" not in result.event_id
    assert requests[0].headers["Authorization"] == "Bearer test-access-token"
    assert "opaque-purchase-token" in str(requests[0].url)


@pytest.mark.asyncio
async def test_google_play_auto_renew_cancellation_keeps_entitlement_until_period_end():
    organization_id = uuid4()

    async def handler(request):
        return httpx.Response(
            200,
            json={
                "externalAccountIdentifiers": {
                    "obfuscatedExternalAccountId": google_play_obfuscated_account_id(organization_id)
                },
                "subscriptionState": "SUBSCRIPTION_STATE_CANCELED",
                "lineItems": [{
                    "productId": "dingdang_pro_monthly",
                    "expiryTime": (datetime.now(UTC) + timedelta(days=14)).isoformat(),
                }],
            },
        )

    verifier = GooglePlayPurchaseVerifier(
        package_name="com.example.dang",
        access_token_provider=_token,
        transport=httpx.MockTransport(handler),
    )
    result = await verifier.verify_subscription(
        organization_id=organization_id,
        package_name="com.example.dang",
        product_id="dingdang_pro_monthly",
        purchase_token="opaque-purchase-token",
    )

    # Play's CANCELED state means auto-renew is off, not that access is revoked.
    assert result.subscription_status == SubscriptionStatus.ACTIVE
    assert result.cancel_at_period_end is True


@pytest.mark.asyncio
async def test_google_play_verifier_rejects_package_and_product_mismatch():
    async def handler(request):
        return httpx.Response(
            200,
            json={
                "subscriptionState": "SUBSCRIPTION_STATE_ACTIVE",
                "lineItems": [{
                    "productId": "different_product",
                    "expiryTime": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
                }],
            },
        )

    verifier = GooglePlayPurchaseVerifier(
        package_name="com.example.dang",
        access_token_provider=_token,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(PurchaseVerificationRejectedError):
        await verifier.verify_subscription(
            organization_id=uuid4(),
            package_name="com.other.app",
            product_id="dingdang_pro_monthly",
            purchase_token="token",
        )
    with pytest.raises(PurchaseVerificationRejectedError):
        await verifier.verify_subscription(
            organization_id=uuid4(),
            package_name="com.example.dang",
            product_id="dingdang_pro_monthly",
            purchase_token="token",
        )


@pytest.mark.asyncio
async def test_google_play_verifier_rejects_expired_subscription_and_handles_api_outage():
    organization_id = uuid4()

    async def expired_handler(request):
        return httpx.Response(
            200,
            json={
                "externalAccountIdentifiers": {
                    "obfuscatedExternalAccountId": google_play_obfuscated_account_id(organization_id)
                },
                "subscriptionState": "SUBSCRIPTION_STATE_ACTIVE",
                "lineItems": [{
                    "productId": "dingdang_pro_monthly",
                    "expiryTime": (datetime.now(UTC) - timedelta(days=1)).isoformat(),
                }],
            },
        )

    verifier = GooglePlayPurchaseVerifier(
        package_name="com.example.dang",
        access_token_provider=_token,
        transport=httpx.MockTransport(expired_handler),
    )
    result = await verifier.verify_subscription(
        organization_id=organization_id,
        package_name="com.example.dang",
        product_id="dingdang_pro_monthly",
        purchase_token="token",
    )
    assert result.subscription_status == SubscriptionStatus.EXPIRED

    async def unavailable_handler(request):
        return httpx.Response(503)

    unavailable = GooglePlayPurchaseVerifier(
        package_name="com.example.dang",
        access_token_provider=_token,
        transport=httpx.MockTransport(unavailable_handler),
    )
    with pytest.raises(PurchaseVerificationUnavailableError):
        await unavailable.verify_subscription(
            organization_id=uuid4(),
            package_name="com.example.dang",
            product_id="dingdang_pro_monthly",
            purchase_token="token",
        )


@pytest.mark.asyncio
async def test_google_play_verifier_rejects_purchase_bound_to_another_organization():
    organization_id = uuid4()

    async def handler(request):
        return httpx.Response(
            200,
            json={
                "externalAccountIdentifiers": {
                    "obfuscatedExternalAccountId": "0" * 64,
                },
                "subscriptionState": "SUBSCRIPTION_STATE_ACTIVE",
                "lineItems": [{
                    "productId": "dingdang_pro_monthly",
                    "expiryTime": (datetime.now(UTC) + timedelta(days=30)).isoformat(),
                }],
            },
        )

    verifier = GooglePlayPurchaseVerifier(
        package_name="com.example.dang",
        access_token_provider=_token,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(PurchaseVerificationRejectedError, match="not bound"):
        await verifier.verify_subscription(
            organization_id=organization_id,
            package_name="com.example.dang",
            product_id="dingdang_pro_monthly",
            purchase_token="opaque-token",
        )

@pytest.mark.asyncio
async def test_google_play_verifier_normalizes_linked_token_and_deferred_line_items_without_exposing_tokens():
    organization_id = uuid4()
    linked_token = "old-linked-purchase-token"

    async def handler(request):
        return httpx.Response(
            200,
            json={
                "externalAccountIdentifiers": {
                    "obfuscatedExternalAccountId": google_play_obfuscated_account_id(organization_id)
                },
                "linkedPurchaseToken": linked_token,
                "subscriptionState": "SUBSCRIPTION_STATE_ACTIVE",
                "lineItems": [
                    {
                        "productId": "basic_monthly",
                        "expiryTime": (datetime.now(UTC) + timedelta(days=12)).isoformat(),
                        "deferredItemReplacement": {"productId": "pro_monthly"},
                    },
                    {
                        "productId": "pro_monthly",
                        "itemReplacement": {
                            "productId": "basic_monthly",
                            "replacementMode": "DEFERRED",
                        },
                    },
                ],
            },
        )

    verifier = GooglePlayPurchaseVerifier(
        package_name="com.example.dang",
        access_token_provider=_token,
        transport=httpx.MockTransport(handler),
    )
    result = await verifier.verify_subscription(
        organization_id=organization_id,
        package_name="com.example.dang",
        product_id="basic_monthly",
        purchase_token="new-purchase-token",
    )

    assert result.linked_purchase_token == linked_token
    assert result.product_id == "basic_monthly"
    assert len(result.line_items) == 2
    assert result.line_items[0].expiry_time is not None
    assert result.line_items[0].deferred_replacement_product_id == "pro_monthly"
    assert result.line_items[1].expiry_time is None
    assert result.line_items[1].replacement_product_id == "basic_monthly"
    assert result.line_items[1].replacement_mode == "DEFERRED"
    assert linked_token not in repr(result)


@pytest.mark.asyncio
async def test_google_play_verifier_exposes_expired_token_context_for_trusted_resolution():
    expired_token = "expired-old-purchase-token"
    expired_account_id = "a" * 64

    async def handler(request):
        return httpx.Response(
            200,
            json={
                "outOfAppPurchaseContext": {
                    "expiredPurchaseToken": expired_token,
                    "expiredExternalAccountIdentifiers": {
                        "obfuscatedExternalAccountId": expired_account_id,
                    },
                },
                "subscriptionState": "SUBSCRIPTION_STATE_ACTIVE",
                "lineItems": [{
                    "productId": "pro_monthly",
                    "expiryTime": (datetime.now(UTC) + timedelta(days=30)).isoformat(),
                }],
            },
        )

    verifier = GooglePlayPurchaseVerifier(
        package_name="com.example.dang",
        access_token_provider=_token,
        transport=httpx.MockTransport(handler),
    )
    result = await verifier.verify_subscription(
        organization_id=None,
        package_name="com.example.dang",
        product_id="pro_monthly",
        purchase_token="new-purchase-token",
    )

    assert result.organization_id is None
    assert result.expired_purchase_token == expired_token
    assert result.expired_obfuscated_external_account_id == expired_account_id
    assert expired_token not in repr(result)


@pytest.mark.asyncio
async def test_google_play_verifier_rejects_unscoped_response_without_account_binding():
    async def handler(request):
        return httpx.Response(
            200,
            json={
                "subscriptionState": "SUBSCRIPTION_STATE_ACTIVE",
                "lineItems": [{
                    "productId": "pro_monthly",
                    "expiryTime": (datetime.now(UTC) + timedelta(days=30)).isoformat(),
                }],
            },
        )

    verifier = GooglePlayPurchaseVerifier(
        package_name="com.example.dang",
        access_token_provider=_token,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(PurchaseVerificationRejectedError, match="account identifier"):
        await verifier.verify_subscription(
            organization_id=None,
            package_name="com.example.dang",
            product_id="pro_monthly",
            purchase_token="new-purchase-token",
        )


@pytest.mark.asyncio
async def test_google_play_acknowledgement_retries_concurrent_update():
    requests = []
    responses = [409, 200]

    async def handler(request):
        requests.append(request)
        return httpx.Response(responses.pop(0), request=request)

    verifier = GooglePlayPurchaseVerifier(
        package_name="com.example.dang",
        access_token_provider=_token,
        transport=httpx.MockTransport(handler),
    )
    await verifier.acknowledge_subscription(
        product_id="dingdang_pro_monthly",
        purchase_token="opaque-purchase-token",
    )

    assert len(requests) == 2
    assert requests[0].method == "POST"
    assert requests[0].headers["Authorization"] == "Bearer test-access-token"
    assert requests[0].url.path.endswith(
        "/purchases/subscriptions/dingdang_pro_monthly/tokens/opaque-purchase-token:acknowledge"
    )


@pytest.mark.asyncio
async def test_google_play_acknowledgement_does_not_treat_persistent_409_as_success():
    requests = []

    async def handler(request):
        requests.append(request)
        return httpx.Response(409, request=request)

    verifier = GooglePlayPurchaseVerifier(
        package_name="com.example.dang",
        access_token_provider=_token,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(PurchaseVerificationUnavailableError):
        await verifier.acknowledge_subscription(
            product_id="dingdang_pro_monthly",
            purchase_token="opaque-purchase-token",
        )

    assert len(requests) == 3


def test_google_play_token_fingerprint_is_stable_and_product_independent():
    from dang.billing.google_play import google_play_purchase_token_fingerprint

    first = google_play_purchase_token_fingerprint(
        "com.example.dang", "opaque-purchase-token"
    )
    second = google_play_purchase_token_fingerprint(
        "com.example.dang", "opaque-purchase-token"
    )

    assert first == second
    assert first.startswith("play-token:v1:")
    assert "opaque-purchase-token" not in first
    # Product ID is deliberately not an input: a Play replacement may change it.


def test_google_play_token_fingerprint_separates_package_and_token_pairs():
    from dang.billing.google_play import google_play_purchase_token_fingerprint

    baseline = google_play_purchase_token_fingerprint("com.example.dang", "token")
    assert baseline != google_play_purchase_token_fingerprint("com.other.dang", "token")
    assert baseline != google_play_purchase_token_fingerprint("com.example.dang", "token2")


@pytest.mark.parametrize(
    ("package_name", "purchase_token"),
    [
        ("", "token"),
        ("com.example.dang ", "token"),
        ("com.example.dang", ""),
        ("com.example.dang", "token with spaces"),
        ("com.example.dang", "x" * 4097),
    ],
)
def test_google_play_token_fingerprint_rejects_invalid_inputs(package_name, purchase_token):
    from dang.billing.google_play import google_play_purchase_token_fingerprint

    with pytest.raises(ValueError):
        google_play_purchase_token_fingerprint(package_name, purchase_token)

@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("play_state", "expected_status"),
    [
        ("SUBSCRIPTION_STATE_ACTIVE", SubscriptionStatus.ACTIVE),
        ("SUBSCRIPTION_STATE_IN_GRACE_PERIOD", SubscriptionStatus.GRACE_PERIOD),
        ("SUBSCRIPTION_STATE_ON_HOLD", SubscriptionStatus.PAST_DUE),
        ("SUBSCRIPTION_STATE_PAUSED", SubscriptionStatus.SUSPENDED),
        ("SUBSCRIPTION_STATE_PENDING", SubscriptionStatus.PENDING),
        ("SUBSCRIPTION_STATE_EXPIRED", SubscriptionStatus.EXPIRED),
    ],
)
async def test_google_play_verifier_maps_all_entitlement_lifecycle_states(
    play_state, expected_status
):
    organization_id = uuid4()

    async def handler(request):
        return httpx.Response(
            200,
            json={
                "externalAccountIdentifiers": {
                    "obfuscatedExternalAccountId": google_play_obfuscated_account_id(
                        organization_id
                    )
                },
                "subscriptionState": play_state,
                "lineItems": [{
                    "productId": "dingdang_pro_monthly",
                    "expiryTime": (datetime.now(UTC) + timedelta(days=7)).isoformat(),
                }],
            },
        )

    verifier = GooglePlayPurchaseVerifier(
        package_name="com.example.dang",
        access_token_provider=_token,
        transport=httpx.MockTransport(handler),
    )
    result = await verifier.verify_subscription(
        organization_id=organization_id,
        package_name="com.example.dang",
        product_id="dingdang_pro_monthly",
        purchase_token="opaque-purchase-token",
    )

    assert result.subscription_status == expected_status
    assert result.cancel_at_period_end is False
