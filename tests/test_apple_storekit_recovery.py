from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from dang.billing.apple_storekit import ApplePurchaseVerificationRejectedError
from dang.billing.apple_storekit_recovery import AppleSubscriptionRecoveryProcessor
from dang.billing.contracts import SubscriptionStatus, VerifiedProviderEvent


class DatabaseFake:
    def __init__(self, organization_id):
        self.organization_id = organization_id
        self.calls = []

    async def rpc(self, name, payload, *, access_token=None):
        self.calls.append((name, payload))
        return str(self.organization_id)


class AppleApiFake:
    def __init__(self, item, bundle_id="com.example.dang", environment="Sandbox"):
        self.item = item
        self.bundle_id = bundle_id
        self.environment = environment
        self.calls = []
        self.history_calls = []
        self.refund_calls = []

    def get_transaction_history(self, original_transaction_id, revision, request, version):
        self.history_calls.append((original_transaction_id, revision, version))
        return SimpleNamespace(
            bundleId=self.bundle_id,
            environment=self.environment,
            signedTransactions=["signed.history.transaction.jws"],
            hasMore=False,
            revision="history-page-1",
        )

    def get_refund_history(self, original_transaction_id, revision):
        self.refund_calls.append((original_transaction_id, revision))
        return SimpleNamespace(
            signedTransactions=[],
            hasMore=False,
            revision="refund-page-1",
        )

    def get_all_subscription_statuses(self, original_transaction_id):
        self.calls.append(original_transaction_id)
        return SimpleNamespace(
            bundleId=self.bundle_id,
            environment=self.environment,
            data=[
                SimpleNamespace(
                    lastTransactions=[self.item],
                )
            ],
        )


class VerifierFake:
    def __init__(self, organization_id):
        self.organization_id = organization_id
        self.transaction_calls = []
        self.renewal_calls = []
        self.history_calls = []

    async def verify_history_transaction(
        self, *, organization_id, original_transaction_id, signed_transaction_jws
    ):
        self.history_calls.append((organization_id, original_transaction_id, signed_transaction_jws))
        return SimpleNamespace(transactionId="2000000123456789")

    async def verify_subscription(self, *, organization_id, signed_transaction_jws):
        self.transaction_calls.append((organization_id, signed_transaction_jws))
        return VerifiedProviderEvent(
            provider="apple_iap",
            event_id="apple-transaction:2000000123456789",
            event_type="storekit_transaction_verified",
            organization_id=self.organization_id,
            subscription_status=SubscriptionStatus.ACTIVE,
            current_period_end=datetime.now(UTC) + timedelta(days=30),
            provider_subscription_id="apple-subscription:2000000123450000",
            product_id="dang.pro.monthly",
            provider_event_at=datetime(2026, 12, 5, tzinfo=UTC),
        )

    async def verify_renewal_info(self, signed_renewal_info):
        self.renewal_calls.append(signed_renewal_info)
        return SimpleNamespace(
            originalTransactionId="2000000123450000",
            bundleId="com.example.dang",
            environment="Sandbox",
            autoRenewStatus=0,
            signedDate=int(datetime(2026, 12, 5, 1, tzinfo=UTC).timestamp() * 1000),
            gracePeriodExpiresDate=int(
                (datetime.now(UTC) + timedelta(days=3)).timestamp() * 1000
            ),
        )


class SubscriptionServiceFake:
    def __init__(self):
        self.events = []

    async def apply_verified_notification_event(self, *, event):
        self.events.append(event)
        return {
            "subscription_id": str(uuid4()),
            "status": event.subscription_status.value,
            "was_replayed": False,
        }


def make_item(status=4, original_transaction_id="2000000123450000"):
    return SimpleNamespace(
        status=status,
        originalTransactionId=original_transaction_id,
        signedTransactionInfo="signed.transaction.jws",
        signedRenewalInfo="signed.renewal.jws",
    )


@pytest.mark.asyncio
async def test_recovery_reconciles_verified_grace_period_and_preserves_renewal_preference():
    organization_id = uuid4()
    api = AppleApiFake(make_item())
    verifier = VerifierFake(organization_id)
    subscriptions = SubscriptionServiceFake()
    processor = AppleSubscriptionRecoveryProcessor(
        api_client=api,
        verifier=verifier,
        subscriptions=subscriptions,
        client=DatabaseFake(organization_id),
        expected_bundle_id="com.example.dang",
        expected_environment="Sandbox",
    )

    result = await processor(
        organization_id=organization_id,
        original_transaction_id="2000000123450000",
        dry_run=False,
    )

    assert result["result"] == "reconciled"
    assert result["status"] == "grace_period"
    assert result["cancel_at_period_end"] is True
    assert result["was_replayed"] is False
    assert api.calls == ["2000000123450000"]
    assert verifier.transaction_calls == [
        (organization_id, "signed.transaction.jws")
    ]
    assert verifier.renewal_calls == ["signed.renewal.jws"]
    assert len(verifier.history_calls) == 1
    assert result["verified_transaction_count"] == 1
    assert result["verified_refund_count"] == 0
    assert len(subscriptions.events) == 1
    assert subscriptions.events[0].subscription_status == SubscriptionStatus.GRACE_PERIOD
    assert subscriptions.events[0].event_id.startswith("apple-recovery:")


@pytest.mark.asyncio
async def test_recovery_rejects_subscription_not_bound_to_organization_before_apple_lookup():
    organization_id = uuid4()
    api = AppleApiFake(make_item())
    processor = AppleSubscriptionRecoveryProcessor(
        api_client=api,
        verifier=VerifierFake(organization_id),
        subscriptions=SubscriptionServiceFake(),
        client=DatabaseFake(uuid4()),
        expected_bundle_id="com.example.dang",
        expected_environment="Sandbox",
    )

    with pytest.raises(ApplePurchaseVerificationRejectedError, match="not linked"):
        await processor(
            organization_id=organization_id,
            original_transaction_id="2000000123450000",
        )
    assert api.calls == []


@pytest.mark.asyncio
async def test_recovery_rejects_ambiguous_matching_status_items():
    organization_id = uuid4()
    api = AppleApiFake(make_item())
    api.item2 = make_item()
    api.get_all_subscription_statuses = lambda transaction_id: SimpleNamespace(
        bundleId="com.example.dang",
        environment="Sandbox",
        data=[
            SimpleNamespace(lastTransactions=[api.item, api.item2])
        ]
    )
    processor = AppleSubscriptionRecoveryProcessor(
        api_client=api,
        verifier=VerifierFake(organization_id),
        subscriptions=SubscriptionServiceFake(),
        client=DatabaseFake(organization_id),
        expected_bundle_id="com.example.dang",
        expected_environment="Sandbox",
    )

    with pytest.raises(ApplePurchaseVerificationRejectedError, match="exactly one"):
        await processor(
            organization_id=organization_id,
            original_transaction_id="2000000123450000",
        )


@pytest.mark.asyncio
async def test_recovery_rejects_mismatched_signed_renewal_transaction():
    organization_id = uuid4()
    verifier = VerifierFake(organization_id)

    async def wrong_renewal(_):
        return SimpleNamespace(
            originalTransactionId="2000000999999999",
            bundleId="com.example.dang",
            environment="Sandbox",
            autoRenewStatus=1,
            signedDate=int(datetime.now(UTC).timestamp() * 1000),
        )

    verifier.verify_renewal_info = wrong_renewal
    processor = AppleSubscriptionRecoveryProcessor(
        api_client=AppleApiFake(make_item()),
        verifier=verifier,
        subscriptions=SubscriptionServiceFake(),
        client=DatabaseFake(organization_id),
        expected_bundle_id="com.example.dang",
        expected_environment="Sandbox",
    )

    with pytest.raises(ApplePurchaseVerificationRejectedError, match="does not match"):
        await processor(
            organization_id=organization_id,
            original_transaction_id="2000000123450000",
        )


@pytest.mark.asyncio
async def test_recovery_rejects_signed_transaction_for_different_original_id():
    organization_id = uuid4()
    verifier = VerifierFake(organization_id)
    original_verify = verifier.verify_subscription

    async def wrong_transaction(*, organization_id, signed_transaction_jws):
        event = await original_verify(
            organization_id=organization_id,
            signed_transaction_jws=signed_transaction_jws,
        )
        from dataclasses import replace

        return replace(
            event,
            provider_subscription_id="apple-subscription:2000000999999999",
        )

    verifier.verify_subscription = wrong_transaction
    processor = AppleSubscriptionRecoveryProcessor(
        api_client=AppleApiFake(make_item()),
        verifier=verifier,
        subscriptions=SubscriptionServiceFake(),
        client=DatabaseFake(organization_id),
        expected_bundle_id="com.example.dang",
        expected_environment="Sandbox",
    )

    with pytest.raises(ApplePurchaseVerificationRejectedError, match="does not match"):
        await processor(
            organization_id=organization_id,
            original_transaction_id="2000000123450000",
        )


@pytest.mark.asyncio
async def test_recovery_dry_run_does_not_persist_subscription_state():
    organization_id = uuid4()
    subscriptions = SubscriptionServiceFake()
    processor = AppleSubscriptionRecoveryProcessor(
        api_client=AppleApiFake(make_item(status=1)),
        verifier=VerifierFake(organization_id),
        subscriptions=subscriptions,
        client=DatabaseFake(organization_id),
        expected_bundle_id="com.example.dang",
        expected_environment="Sandbox",
    )

    result = await processor(
        organization_id=organization_id,
        original_transaction_id="2000000123450000",
    )

    assert result["result"] == "dry_run"
    assert result["status"] == "active"
    assert result["was_replayed"] is None
    assert result["verified_transaction_count"] == 1
    assert subscriptions.events == []
