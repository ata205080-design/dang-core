from datetime import UTC, datetime, timedelta
from enum import Enum
from types import SimpleNamespace
from uuid import uuid4

import pytest

from dang.billing.apple_storekit import (
    ApplePurchaseVerificationRejectedError,
    AppleStoreKitPurchaseVerifier,
    apple_app_account_token,
)
from dang.billing.contracts import SubscriptionStatus


class AppleTypeFake(str, Enum):
    AUTO_RENEWABLE_SUBSCRIPTION = "Auto-Renewable Subscription"
    NON_CONSUMABLE = "Non-Consumable"


class SignedVerifierFake:
    def __init__(self, transaction=None, error=None, notification=None, renewal_info=None):
        self.transaction = transaction
        self.error = error
        self.notification = notification
        self.renewal_info = renewal_info
        self.calls = []
        self.notification_calls = []
        self.renewal_calls = []

    def verify_and_decode_transaction(self, signed_transaction):
        self.calls.append(signed_transaction)
        if self.error:
            raise self.error
        return self.transaction

    def verify_and_decode_notification(self, signed_payload):
        self.notification_calls.append(signed_payload)
        if self.error:
            raise self.error
        return self.notification

    def verify_and_decode_renewal_info(self, signed_renewal_info):
        self.renewal_calls.append(signed_renewal_info)
        if self.error:
            raise self.error
        return self.renewal_info


def transaction_for(organization_id, **overrides):
    values = {
        "bundleId": "com.example.dang",
        "environment": "Sandbox",
        "productId": "dang.pro.monthly",
        "type": AppleTypeFake.AUTO_RENEWABLE_SUBSCRIPTION,
        "isUpgraded": False,
        "appAccountToken": apple_app_account_token(organization_id),
        "transactionId": "2000000123456789",
        "originalTransactionId": "2000000123450000",
        "expiresDate": int((datetime.now(UTC) + timedelta(days=30)).timestamp() * 1000),
        "revocationDate": None,
        "signedDate": int(datetime.now(UTC).timestamp() * 1000),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def verifier(organization_id, transaction):
    fake = SignedVerifierFake(transaction=transaction)
    instance = AppleStoreKitPurchaseVerifier(
        bundle_id="com.example.dang",
        environment="Sandbox",
        root_certificates=[b"test-root"],
        signed_data_verifier=fake,
    )
    return instance, fake


@pytest.mark.asyncio
async def test_storekit_verifier_checks_signature_result_bundle_product_and_org_binding():
    organization_id = uuid4()
    instance, fake = verifier(organization_id, transaction_for(organization_id))

    event = await instance.verify_subscription(
        organization_id=organization_id,
        signed_transaction_jws="header.payload.signature",
    )

    assert fake.calls == ["header.payload.signature"]
    assert event.provider == "apple_iap"
    assert event.product_id == "dang.pro.monthly"
    assert event.organization_id == organization_id
    assert event.subscription_status == SubscriptionStatus.ACTIVE
    assert event.provider_subscription_id == "apple-subscription:2000000123450000"
    assert event.event_id == "apple-transaction:2000000123456789"
    assert event.current_period_end.tzinfo is not None


@pytest.mark.asyncio
async def test_storekit_verifier_rejects_wrong_org_and_bundle():
    organization_id = uuid4()
    wrong_org = uuid4()
    instance, _ = verifier(organization_id, transaction_for(wrong_org))
    with pytest.raises(ApplePurchaseVerificationRejectedError, match="not bound"):
        await instance.verify_subscription(
            organization_id=organization_id,
            signed_transaction_jws="header.payload.signature",
        )

    instance, _ = verifier(
        organization_id,
        transaction_for(organization_id, bundleId="com.example.other"),
    )
    with pytest.raises(ApplePurchaseVerificationRejectedError, match="bundle ID"):
        await instance.verify_subscription(
            organization_id=organization_id,
            signed_transaction_jws="header.payload.signature",
        )

    instance, _ = verifier(
        organization_id,
        transaction_for(organization_id, environment="Production"),
    )
    with pytest.raises(ApplePurchaseVerificationRejectedError, match="environment"):
        await instance.verify_subscription(
            organization_id=organization_id,
            signed_transaction_jws="header.payload.signature",
        )


@pytest.mark.asyncio
async def test_storekit_verifier_maps_expired_and_revoked_transactions():
    organization_id = uuid4()
    expired = int((datetime.now(UTC) - timedelta(days=1)).timestamp() * 1000)
    instance, _ = verifier(organization_id, transaction_for(organization_id, expiresDate=expired))
    event = await instance.verify_subscription(
        organization_id=organization_id,
        signed_transaction_jws="header.payload.signature",
    )
    assert event.subscription_status == SubscriptionStatus.EXPIRED

    revoked = int(datetime.now(UTC).timestamp() * 1000)
    instance, _ = verifier(
        organization_id,
        transaction_for(organization_id, revocationDate=revoked),
    )
    event = await instance.verify_subscription(
        organization_id=organization_id,
        signed_transaction_jws="header.payload.signature",
    )
    assert event.subscription_status == SubscriptionStatus.CANCELED


@pytest.mark.asyncio
async def test_storekit_verifier_rejects_non_subscription_and_upgraded_transactions():
    organization_id = uuid4()
    for overrides in (
        {"type": AppleTypeFake.NON_CONSUMABLE},
        {"isUpgraded": True},
    ):
        instance, _ = verifier(organization_id, transaction_for(organization_id, **overrides))
        with pytest.raises(ApplePurchaseVerificationRejectedError, match="auto-renewable"):
            await instance.verify_subscription(
                organization_id=organization_id,
                signed_transaction_jws="header.payload.signature",
            )


@pytest.mark.asyncio
async def test_storekit_verifier_rejects_malformed_jws_and_missing_expiry():
    organization_id = uuid4()
    instance, _ = verifier(organization_id, transaction_for(organization_id))
    with pytest.raises(ApplePurchaseVerificationRejectedError):
        await instance.verify_subscription(
            organization_id=organization_id,
            signed_transaction_jws="not-a-jws",
        )

    instance, _ = verifier(
        organization_id,
        transaction_for(organization_id, expiresDate=None),
    )
    with pytest.raises(ApplePurchaseVerificationRejectedError, match="expiry"):
        await instance.verify_subscription(
            organization_id=organization_id,
            signed_transaction_jws="header.payload.signature",
        )


def test_app_account_token_is_stable_and_organization_scoped():
    first = uuid4()
    second = uuid4()
    assert apple_app_account_token(first) == apple_app_account_token(first)
    assert apple_app_account_token(first) != apple_app_account_token(second)

@pytest.mark.asyncio
async def test_storekit_verifier_validates_signed_notification_and_nested_transaction():
    organization_id = uuid4()
    transaction = transaction_for(organization_id)
    renewal_info = SimpleNamespace(autoRenewStatus=0)
    notification = SimpleNamespace(
        data=SimpleNamespace(
            bundleId="com.example.dang",
            environment="Sandbox",
            signedTransactionInfo="nested.signed.transaction",
            signedRenewalInfo="nested.signed.renewal",
            status=1,
        )
    )
    fake = SignedVerifierFake(
        transaction=transaction, notification=notification, renewal_info=renewal_info
    )
    instance = AppleStoreKitPurchaseVerifier(
        bundle_id="com.example.dang",
        environment="Sandbox",
        root_certificates=[b"test-root"],
        signed_data_verifier=fake,
    )

    decoded, nested, verified_renewal, verified_status = await instance.verify_notification("header.payload.signature")

    assert decoded is notification
    assert nested == ("nested.signed.transaction", transaction)
    assert verified_renewal is renewal_info
    assert verified_status == 1
    assert fake.renewal_calls == ["nested.signed.renewal"]
    assert fake.notification_calls == ["header.payload.signature"]
    assert fake.calls == ["nested.signed.transaction"]


@pytest.mark.asyncio
async def test_storekit_verifier_rejects_notification_for_another_bundle_or_environment():
    for bundle_id, environment in (
        ("com.example.other", "Sandbox"),
        ("com.example.dang", "Production"),
    ):
        notification = SimpleNamespace(
            data=SimpleNamespace(
                bundleId=bundle_id,
                environment=environment,
                signedTransactionInfo=None,
            signedRenewalInfo=None,
            )
        )
        fake = SignedVerifierFake(notification=notification)
        instance = AppleStoreKitPurchaseVerifier(
            bundle_id="com.example.dang",
            environment="Sandbox",
            root_certificates=[b"test-root"],
            signed_data_verifier=fake,
        )
        with pytest.raises(ApplePurchaseVerificationRejectedError, match="application identity"):
            await instance.verify_notification("header.payload.signature")


@pytest.mark.asyncio
async def test_history_verifier_checks_org_chain_and_accepts_signed_upgraded_history_rows():
    organization_id = uuid4()
    transaction = transaction_for(organization_id, isUpgraded=True)
    instance, fake = verifier(organization_id, transaction)

    decoded = await instance.verify_history_transaction(
        organization_id=organization_id,
        original_transaction_id="2000000123450000",
        signed_transaction_jws="header.payload.signature",
    )

    assert decoded is transaction
    assert fake.calls == ["header.payload.signature"]


@pytest.mark.asyncio
async def test_history_verifier_rejects_transaction_bound_to_another_organization():
    organization_id = uuid4()
    other_organization_id = uuid4()
    instance, _ = verifier(
        organization_id,
        transaction_for(other_organization_id),
    )

    with pytest.raises(ApplePurchaseVerificationRejectedError, match="not bound"):
        await instance.verify_history_transaction(
            organization_id=organization_id,
            original_transaction_id="2000000123450000",
            signed_transaction_jws="header.payload.signature",
        )
