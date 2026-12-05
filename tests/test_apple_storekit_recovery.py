from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from dang.billing.apple_storekit import ApplePurchaseVerificationRejectedError
from dang.billing.apple_storekit_recovery import AppleSubscriptionRecoveryProcessor
from dang.billing.apple_storekit_service import AppleSubscriptionUnavailableError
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
        self.history_calls.append(
            (organization_id, original_transaction_id, signed_transaction_jws)
        )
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
    assert subscriptions.events[0].provider_event_at == datetime(2026, 12, 5, 1, tzinfo=UTC)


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


@pytest.mark.asyncio
async def test_recovery_verifies_all_history_and_refund_pages_before_persisting():
    organization_id = uuid4()

    class PagedAppleApi(AppleApiFake):
        def get_transaction_history(self, original_transaction_id, revision, request, version):
            if revision is None:
                return SimpleNamespace(
                    bundleId=self.bundle_id,
                    environment=self.environment,
                    signedTransactions=["history.page.one"],
                    hasMore=True,
                    revision="history-revision-one",
                )
            assert revision == "history-revision-one"
            return SimpleNamespace(
                bundleId=self.bundle_id,
                environment=self.environment,
                signedTransactions=["history.page.two"],
                hasMore=False,
                revision="history-revision-two",
            )

        def get_refund_history(self, original_transaction_id, revision):
            if revision is None:
                return SimpleNamespace(
                    signedTransactions=["refund.page.one"],
                    hasMore=True,
                    revision="refund-revision-one",
                )
            assert revision == "refund-revision-one"
            return SimpleNamespace(
                signedTransactions=[],
                hasMore=False,
                revision="refund-revision-two",
            )

    verifier = VerifierFake(organization_id)

    async def verify_history(*, organization_id, original_transaction_id, signed_transaction_jws):
        transaction_id = {
            "history.page.one": "2000000123456789",
            "history.page.two": "2000000123456790",
            "refund.page.one": "2000000123456790",
        }[signed_transaction_jws]
        return SimpleNamespace(
            transactionId=transaction_id,
            revocationDate=(
                int(datetime.now(UTC).timestamp() * 1000)
                if signed_transaction_jws == "refund.page.one"
                else None
            ),
        )

    verifier.verify_history_transaction = verify_history
    subscriptions = SubscriptionServiceFake()
    processor = AppleSubscriptionRecoveryProcessor(
        api_client=PagedAppleApi(make_item(status=1)),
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
    assert result["transaction_history_pages"] == 2
    assert result["verified_transaction_count"] == 2
    assert result["refund_history_pages"] == 2
    assert result["verified_refund_count"] == 1
    assert len(subscriptions.events) == 1


@pytest.mark.asyncio
async def test_recovery_fails_closed_when_transaction_history_pagination_is_incomplete():
    organization_id = uuid4()

    class IncompleteHistoryApi(AppleApiFake):
        def get_transaction_history(self, original_transaction_id, revision, request, version):
            return SimpleNamespace(
                bundleId=self.bundle_id,
                environment=self.environment,
                signedTransactions=["signed.history.transaction.jws"],
                hasMore=True,
                revision="same-revision",
            )

    processor = AppleSubscriptionRecoveryProcessor(
        api_client=IncompleteHistoryApi(make_item()),
        verifier=VerifierFake(organization_id),
        subscriptions=SubscriptionServiceFake(),
        client=DatabaseFake(organization_id),
        expected_bundle_id="com.example.dang",
        expected_environment="Sandbox",
    )
    processor._MAX_HISTORY_PAGES = 1

    with pytest.raises(ApplePurchaseVerificationRejectedError, match="pagination limit"):
        await processor(
            organization_id=organization_id,
            original_transaction_id="2000000123450000",
            dry_run=False,
        )


@pytest.mark.parametrize(
    ("apple_status", "expected_status"),
    [
        (1, "active"),
        (2, "expired"),
        (3, "past_due"),
        (4, "grace_period"),
        (5, "canceled"),
    ],
)
@pytest.mark.asyncio
async def test_recovery_maps_all_apple_subscription_status_values(apple_status, expected_status):
    organization_id = uuid4()
    processor = AppleSubscriptionRecoveryProcessor(
        api_client=AppleApiFake(make_item(status=apple_status)),
        verifier=VerifierFake(organization_id),
        subscriptions=SubscriptionServiceFake(),
        client=DatabaseFake(organization_id),
        expected_bundle_id="com.example.dang",
        expected_environment="Sandbox",
    )

    result = await processor(
        organization_id=organization_id,
        original_transaction_id="2000000123450000",
    )

    assert result["result"] == "dry_run"
    assert result["status"] == expected_status


@pytest.mark.asyncio
async def test_recovery_rejects_active_status_when_current_transaction_is_still_refunded():
    organization_id = uuid4()

    class RefundedAppleApi(AppleApiFake):
        def get_transaction_history(self, original_transaction_id, revision, request, version):
            return SimpleNamespace(
                bundleId=self.bundle_id,
                environment=self.environment,
                signedTransactions=["refunded.current.transaction"],
                hasMore=False,
                revision="history-page-1",
            )

        def get_refund_history(self, original_transaction_id, revision):
            return SimpleNamespace(
                signedTransactions=["refunded.current.transaction"],
                hasMore=False,
                revision="refund-page-1",
            )

    verifier = VerifierFake(organization_id)

    async def verify_refunded_history(
        *, organization_id, original_transaction_id, signed_transaction_jws
    ):
        assert signed_transaction_jws == "refunded.current.transaction"
        return SimpleNamespace(
            transactionId="2000000123456789",
            revocationDate=int(datetime.now(UTC).timestamp() * 1000),
        )

    verifier.verify_history_transaction = verify_refunded_history
    processor = AppleSubscriptionRecoveryProcessor(
        api_client=RefundedAppleApi(make_item(status=1)),
        verifier=verifier,
        subscriptions=SubscriptionServiceFake(),
        client=DatabaseFake(organization_id),
        expected_bundle_id="com.example.dang",
        expected_environment="Sandbox",
    )

    with pytest.raises(ApplePurchaseVerificationRejectedError, match="conflicts"):
        await processor(
            organization_id=organization_id,
            original_transaction_id="2000000123450000",
        )


@pytest.mark.asyncio
async def test_recovery_accepts_active_status_after_refund_is_reversed():
    organization_id = uuid4()
    processor = AppleSubscriptionRecoveryProcessor(
        api_client=AppleApiFake(make_item(status=1)),
        verifier=VerifierFake(organization_id),
        subscriptions=SubscriptionServiceFake(),
        client=DatabaseFake(organization_id),
        expected_bundle_id="com.example.dang",
        expected_environment="Sandbox",
    )

    result = await processor(
        organization_id=organization_id,
        original_transaction_id="2000000123450000",
    )

    assert result["status"] == "active"
    assert result["verified_refund_count"] == 0


@pytest.mark.asyncio
async def test_recovery_keeps_upgraded_history_rows_but_reconciles_current_replacement_product():
    organization_id = uuid4()

    class UpgradeAppleApi(AppleApiFake):
        def get_transaction_history(self, original_transaction_id, revision, request, version):
            return SimpleNamespace(
                bundleId=self.bundle_id,
                environment=self.environment,
                signedTransactions=["old.upgraded.transaction", "new.current.transaction"],
                hasMore=False,
                revision="history-page-1",
            )

    verifier = VerifierFake(organization_id)

    async def verify_upgrade_history(
        *, organization_id, original_transaction_id, signed_transaction_jws
    ):
        return SimpleNamespace(
            transactionId=(
                "2000000123456788"
                if signed_transaction_jws == "old.upgraded.transaction"
                else "2000000123456789"
            ),
            isUpgraded=signed_transaction_jws == "old.upgraded.transaction",
        )

    original_verify = verifier.verify_subscription

    async def verify_replacement(*, organization_id, signed_transaction_jws):
        event = await original_verify(
            organization_id=organization_id,
            signed_transaction_jws=signed_transaction_jws,
        )
        return replace(
            event,
            event_id="apple-transaction:2000000123456789",
            product_id="dang.pro.annual",
        )

    verifier.verify_history_transaction = verify_upgrade_history
    verifier.verify_subscription = verify_replacement
    subscriptions = SubscriptionServiceFake()
    processor = AppleSubscriptionRecoveryProcessor(
        api_client=UpgradeAppleApi(make_item(status=1)),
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

    assert result["verified_transaction_count"] == 2
    assert result["status"] == "active"
    assert subscriptions.events[0].product_id == "dang.pro.annual"


@pytest.mark.asyncio
async def test_recovery_does_not_persist_when_refund_history_pagination_is_incomplete():
    organization_id = uuid4()

    class IncompleteRefundApi(AppleApiFake):
        def get_refund_history(self, original_transaction_id, revision):
            return SimpleNamespace(
                signedTransactions=[],
                hasMore=True,
                revision="same-refund-revision",
            )

    subscriptions = SubscriptionServiceFake()
    processor = AppleSubscriptionRecoveryProcessor(
        api_client=IncompleteRefundApi(make_item(status=1)),
        verifier=VerifierFake(organization_id),
        subscriptions=subscriptions,
        client=DatabaseFake(organization_id),
        expected_bundle_id="com.example.dang",
        expected_environment="Sandbox",
    )
    processor._MAX_REFUND_PAGES = 1

    with pytest.raises(ApplePurchaseVerificationRejectedError, match="pagination limit"):
        await processor(
            organization_id=organization_id,
            original_transaction_id="2000000123450000",
            dry_run=False,
        )

    assert subscriptions.events == []


@pytest.mark.asyncio
async def test_recovery_treats_apple_api_rate_limit_as_retryable_unavailability():
    organization_id = uuid4()

    class RateLimitedAppleApi(AppleApiFake):
        def get_transaction_history(self, original_transaction_id, revision, request, version):
            raise RuntimeError("HTTP 429 Too Many Requests")

    processor = AppleSubscriptionRecoveryProcessor(
        api_client=RateLimitedAppleApi(make_item(status=1)),
        verifier=VerifierFake(organization_id),
        subscriptions=SubscriptionServiceFake(),
        client=DatabaseFake(organization_id),
        expected_bundle_id="com.example.dang",
        expected_environment="Sandbox",
    )

    with pytest.raises(AppleSubscriptionUnavailableError, match="temporarily unavailable"):
        await processor(
            organization_id=organization_id,
            original_transaction_id="2000000123450000",
        )


@pytest.mark.asyncio
async def test_recovery_rejects_repeated_apple_history_revision():
    organization_id = uuid4()

    class RepeatedRevisionApi(AppleApiFake):
        def get_transaction_history(self, original_transaction_id, revision, request, version):
            if revision is None:
                return SimpleNamespace(
                    bundleId=self.bundle_id,
                    environment=self.environment,
                    signedTransactions=["signed.history.transaction.jws"],
                    hasMore=True,
                    revision="same-revision",
                )
            return SimpleNamespace(
                bundleId=self.bundle_id,
                environment=self.environment,
                signedTransactions=[],
                hasMore=True,
                revision="same-revision",
            )

    processor = AppleSubscriptionRecoveryProcessor(
        api_client=RepeatedRevisionApi(make_item(status=1)),
        verifier=VerifierFake(organization_id),
        subscriptions=SubscriptionServiceFake(),
        client=DatabaseFake(organization_id),
        expected_bundle_id="com.example.dang",
        expected_environment="Sandbox",
    )

    with pytest.raises(ApplePurchaseVerificationRejectedError, match="pagination token"):
        await processor(
            organization_id=organization_id,
            original_transaction_id="2000000123450000",
        )


@pytest.mark.asyncio
async def test_recovery_rejects_duplicate_transaction_across_history_pages():
    organization_id = uuid4()

    class DuplicateHistoryApi(AppleApiFake):
        def get_transaction_history(self, original_transaction_id, revision, request, version):
            if revision is None:
                return SimpleNamespace(
                    bundleId=self.bundle_id,
                    environment=self.environment,
                    signedTransactions=["signed.history.transaction.jws"],
                    hasMore=True,
                    revision="history-revision-one",
                )
            return SimpleNamespace(
                bundleId=self.bundle_id,
                environment=self.environment,
                signedTransactions=["signed.history.transaction.jws"],
                hasMore=False,
                revision="history-revision-two",
            )

    processor = AppleSubscriptionRecoveryProcessor(
        api_client=DuplicateHistoryApi(make_item(status=1)),
        verifier=VerifierFake(organization_id),
        subscriptions=SubscriptionServiceFake(),
        client=DatabaseFake(organization_id),
        expected_bundle_id="com.example.dang",
        expected_environment="Sandbox",
    )

    with pytest.raises(ApplePurchaseVerificationRejectedError, match="duplicate transaction"):
        await processor(
            organization_id=organization_id,
            original_transaction_id="2000000123450000",
        )
