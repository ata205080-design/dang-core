from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from typing import ClassVar
from uuid import UUID

from dang.billing.apple_storekit import (
    ApplePurchaseVerificationRejectedError,
    AppleStoreKitPurchaseVerifier,
)
from dang.billing.apple_storekit_service import (
    AppleStoreKitSubscriptionService,
    AppleSubscriptionUnavailableError,
)
from dang.billing.contracts import SubscriptionStatus
from dang.integrations.supabase_rest import SupabaseRestClient


class AppleSubscriptionRecoveryProcessor:
    """Reconcile one already-bound organization subscription against Apple's signed status API."""

    _MAX_HISTORY_PAGES: ClassVar[int] = 20
    _MAX_REFUND_PAGES: ClassVar[int] = 20
    _STATUS_MAP: ClassVar[dict[int, SubscriptionStatus]] = {
        1: SubscriptionStatus.ACTIVE,
        2: SubscriptionStatus.EXPIRED,
        3: SubscriptionStatus.PAST_DUE,
        4: SubscriptionStatus.GRACE_PERIOD,
        5: SubscriptionStatus.CANCELED,
    }

    def __init__(
        self,
        *,
        api_client,
        verifier: AppleStoreKitPurchaseVerifier,
        subscriptions: AppleStoreKitSubscriptionService,
        client: SupabaseRestClient,
        expected_bundle_id: str,
        expected_environment: str,
    ) -> None:
        self._api_client = api_client
        self._verifier = verifier
        self._subscriptions = subscriptions
        self._client = client
        self._expected_bundle_id = expected_bundle_id
        self._expected_environment = expected_environment

    async def _fetch_transaction_history(
        self, *, organization_id: UUID, original_transaction_id: str
    ) -> tuple[set[str], int]:
        from appstoreserverlibrary.api_client import GetTransactionHistoryVersion
        from appstoreserverlibrary.models.TransactionHistoryRequest import (
            Order,
            ProductType,
            TransactionHistoryRequest,
        )

        request = TransactionHistoryRequest(
            sort=Order.DESCENDING,
            productTypes=[ProductType.AUTO_RENEWABLE],
        )
        revision = None
        seen_revisions: set[str] = set()
        transaction_ids: set[str] = set()
        page_count = 0
        while True:
            if page_count >= self._MAX_HISTORY_PAGES:
                raise ApplePurchaseVerificationRejectedError(
                    "Apple transaction history exceeds the safe pagination limit"
                )
            try:
                response = await asyncio.to_thread(
                    self._api_client.get_transaction_history,
                    original_transaction_id,
                    revision,
                    request,
                    GetTransactionHistoryVersion.V2,
                )
            except Exception as exc:
                raise AppleSubscriptionUnavailableError(
                    "Apple transaction history lookup is temporarily unavailable"
                ) from exc
            response_environment = getattr(response, "environment", None)
            response_environment = getattr(
                response_environment, "value", response_environment
            )
            if (
                getattr(response, "bundleId", None) != self._expected_bundle_id
                or response_environment != self._expected_environment
            ):
                raise ApplePurchaseVerificationRejectedError(
                    "Apple history response application identity does not match"
                )
            signed_transactions = getattr(response, "signedTransactions", None)
            has_more = getattr(response, "hasMore", None)
            if not isinstance(signed_transactions, list) or not isinstance(has_more, bool):
                raise ApplePurchaseVerificationRejectedError(
                    "Apple returned an incomplete transaction history page"
                )
            for signed_transaction in signed_transactions:
                transaction = await self._verifier.verify_history_transaction(
                    organization_id=organization_id,
                    original_transaction_id=original_transaction_id,
                    signed_transaction_jws=signed_transaction,
                )
                transaction_id = getattr(transaction, "transactionId", None)
                if transaction_id in transaction_ids:
                    raise ApplePurchaseVerificationRejectedError(
                        "Apple transaction history contains a duplicate transaction"
                    )
                transaction_ids.add(transaction_id)
            page_count += 1
            if not has_more:
                break
            next_revision = getattr(response, "revision", None)
            if (
                not isinstance(next_revision, str)
                or not next_revision
                or next_revision in seen_revisions
            ):
                raise ApplePurchaseVerificationRejectedError(
                    "Apple transaction history pagination token is invalid"
                )
            seen_revisions.add(next_revision)
            revision = next_revision

        if not transaction_ids:
            raise ApplePurchaseVerificationRejectedError(
                "Apple returned no subscription transactions for this organization"
            )
        return transaction_ids, page_count

    async def _fetch_refund_history(
        self,
        *,
        organization_id: UUID,
        original_transaction_id: str,
        transaction_ids: set[str],
    ) -> tuple[set[str], int]:
        revision = None
        seen_revisions: set[str] = set()
        refunded_ids: set[str] = set()
        page_count = 0
        while True:
            if page_count >= self._MAX_REFUND_PAGES:
                raise ApplePurchaseVerificationRejectedError(
                    "Apple refund history exceeds the safe pagination limit"
                )
            try:
                response = await asyncio.to_thread(
                    self._api_client.get_refund_history,
                    original_transaction_id,
                    revision,
                )
            except Exception as exc:
                raise AppleSubscriptionUnavailableError(
                    "Apple refund history lookup is temporarily unavailable"
                ) from exc
            signed_transactions = getattr(response, "signedTransactions", None)
            has_more = getattr(response, "hasMore", None)
            if not isinstance(signed_transactions, list) or not isinstance(has_more, bool):
                raise ApplePurchaseVerificationRejectedError(
                    "Apple returned an incomplete refund history page"
                )
            for signed_transaction in signed_transactions:
                transaction = await self._verifier.verify_history_transaction(
                    organization_id=organization_id,
                    original_transaction_id=original_transaction_id,
                    signed_transaction_jws=signed_transaction,
                )
                transaction_id = getattr(transaction, "transactionId", None)
                revocation_date = getattr(transaction, "revocationDate", None)
                if (
                    transaction_id not in transaction_ids
                    or isinstance(revocation_date, bool)
                    or not isinstance(revocation_date, int)
                    or revocation_date <= 0
                ):
                    raise ApplePurchaseVerificationRejectedError(
                        "Apple refund history contains an unbound or non-revoked transaction"
                    )
                if transaction_id in refunded_ids:
                    raise ApplePurchaseVerificationRejectedError(
                        "Apple refund history contains a duplicate transaction"
                    )
                refunded_ids.add(transaction_id)
            page_count += 1
            if not has_more:
                break
            next_revision = getattr(response, "revision", None)
            if (
                not isinstance(next_revision, str)
                or not next_revision
                or next_revision in seen_revisions
            ):
                raise ApplePurchaseVerificationRejectedError(
                    "Apple refund history pagination token is invalid"
                )
            seen_revisions.add(next_revision)
            revision = next_revision
        return refunded_ids, page_count

    async def __call__(
        self, *, organization_id: UUID, original_transaction_id: str, dry_run: bool = True
    ) -> dict[str, object]:
        if (
            not isinstance(original_transaction_id, str)
            or not original_transaction_id.isdigit()
            or len(original_transaction_id) > 64
        ):
            raise ApplePurchaseVerificationRejectedError(
                "A valid Apple original transaction identifier is required"
            )

        try:
            binding = await self._client.rpc(
                "resolve_apple_subscription_binding",
                {"p_provider_subscription_id": f"apple-subscription:{original_transaction_id}"},
            )
        except Exception as exc:
            raise AppleSubscriptionUnavailableError(
                "Apple subscription binding lookup is unavailable"
            ) from exc
        if str(binding) != str(organization_id):
            raise ApplePurchaseVerificationRejectedError(
                "Apple subscription is not linked to this organization"
            )

        transaction_ids, history_page_count = await self._fetch_transaction_history(
            organization_id=organization_id,
            original_transaction_id=original_transaction_id,
        )
        refunded_transaction_ids, refund_page_count = await self._fetch_refund_history(
            organization_id=organization_id,
            original_transaction_id=original_transaction_id,
            transaction_ids=transaction_ids,
        )

        try:
            response = await asyncio.to_thread(
                self._api_client.get_all_subscription_statuses,
                original_transaction_id,
            )
        except Exception as exc:
            raise AppleSubscriptionUnavailableError(
                "Apple subscription status lookup is temporarily unavailable"
            ) from exc

        response_environment = getattr(response, "environment", None)
        response_environment = getattr(response_environment, "value", response_environment)
        if (
            getattr(response, "bundleId", None) != self._expected_bundle_id
            or response_environment != self._expected_environment
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple status response application identity does not match server configuration"
            )

        groups = getattr(response, "data", None)
        if not isinstance(groups, list):
            raise ApplePurchaseVerificationRejectedError(
                "Apple returned no verifiable subscription status"
            )

        candidates = []
        for group in groups:
            last_transactions = getattr(group, "lastTransactions", None) or []
            for item in last_transactions:
                if getattr(item, "originalTransactionId", None) != original_transaction_id:
                    continue
                candidates.append(item)
        if len(candidates) != 1:
            raise ApplePurchaseVerificationRejectedError(
                "Apple status response did not contain exactly one matching subscription"
            )

        item = candidates[0]
        status_value = getattr(item, "status", None)
        status_value = getattr(status_value, "value", status_value)
        if isinstance(status_value, bool) or status_value not in self._STATUS_MAP:
            raise ApplePurchaseVerificationRejectedError(
                "Apple returned an unsupported subscription status"
            )
        signed_transaction = getattr(item, "signedTransactionInfo", None)
        signed_renewal = getattr(item, "signedRenewalInfo", None)
        if not isinstance(signed_transaction, str) or not signed_transaction:
            raise ApplePurchaseVerificationRejectedError(
                "Apple status response has no signed transaction"
            )
        if not isinstance(signed_renewal, str) or not signed_renewal:
            raise ApplePurchaseVerificationRejectedError(
                "Apple status response has no signed renewal information"
            )

        event = await self._verifier.verify_subscription(
            organization_id=organization_id,
            signed_transaction_jws=signed_transaction,
        )
        transaction_prefix = "apple-transaction:"
        if (
            not event.event_id.startswith(transaction_prefix)
            or event.event_id.removeprefix(transaction_prefix) not in transaction_ids
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple current status transaction is absent from complete transaction history"
            )
        if (
            event.provider != "apple_iap"
            or event.organization_id != organization_id
            or event.provider_subscription_id
            != f"apple-subscription:{original_transaction_id}"
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple signed transaction does not match the requested subscription"
            )
        current_transaction_id = event.event_id.removeprefix("apple-transaction:")
        if (
            current_transaction_id in refunded_transaction_ids
            and status_value != 5
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple current subscription status conflicts with verified refund history"
            )
        renewal = await self._verifier.verify_renewal_info(signed_renewal)
        renewal_environment = getattr(renewal, "environment", None)
        renewal_environment = getattr(renewal_environment, "value", renewal_environment)
        if renewal_environment != self._expected_environment:
            raise ApplePurchaseVerificationRejectedError(
                "Apple signed renewal information application identity does not match"
            )
        renewal_original_id = getattr(renewal, "originalTransactionId", None)
        if renewal_original_id != original_transaction_id:
            raise ApplePurchaseVerificationRejectedError(
                "Apple signed renewal information does not match the requested subscription"
            )

        auto_renew_status = getattr(renewal, "autoRenewStatus", None)
        auto_renew_status = getattr(auto_renew_status, "value", auto_renew_status)
        if (
            isinstance(auto_renew_status, bool)
            or auto_renew_status not in (0, 1)
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple signed renewal information has an invalid auto-renew status"
            )

        period_end = event.current_period_end
        grace_expiry_ms = getattr(renewal, "gracePeriodExpiresDate", None)
        if status_value == 4:
            if (
                isinstance(grace_expiry_ms, bool)
                or not isinstance(grace_expiry_ms, int)
                or grace_expiry_ms <= 0
            ):
                raise ApplePurchaseVerificationRejectedError(
                    "Apple grace-period status has no valid grace-period expiry"
                )
            try:
                period_end = datetime.fromtimestamp(grace_expiry_ms / 1000, tz=UTC)
            except (OverflowError, OSError, ValueError) as exc:
                raise ApplePurchaseVerificationRejectedError(
                    "Apple grace-period expiry is outside the supported range"
                ) from exc

        renewal_signed_ms = getattr(renewal, "signedDate", None)
        if (
            isinstance(renewal_signed_ms, bool)
            or not isinstance(renewal_signed_ms, int)
            or renewal_signed_ms <= 0
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple signed renewal information has no valid signed date"
            )
        try:
            renewal_signed_at = datetime.fromtimestamp(renewal_signed_ms / 1000, tz=UTC)
        except (OverflowError, OSError, ValueError) as exc:
            raise ApplePurchaseVerificationRejectedError(
                "Apple renewal signed date is outside the supported range"
            ) from exc
        provider_event_at = max(event.provider_event_at, renewal_signed_at)
        recovered_event = replace(
            event,
            event_id=(
                f"apple-recovery:{original_transaction_id}:"
                f"{renewal_signed_ms}:{status_value}"
            ),
            event_type="storekit_subscription_status_recovered",
            subscription_status=self._STATUS_MAP[status_value],
            current_period_end=period_end,
            cancel_at_period_end=(auto_renew_status == 0),
            provider_event_at=provider_event_at,
        )
        if not isinstance(dry_run, bool):
            raise TypeError("Recovery dry_run flag must be boolean")
        if dry_run:
            return {
                "result": "dry_run",
                "status": recovered_event.subscription_status.value,
                "current_period_end": recovered_event.current_period_end.isoformat(),
                "cancel_at_period_end": recovered_event.cancel_at_period_end,
                "was_replayed": None,
                "transaction_history_pages": history_page_count,
                "verified_transaction_count": len(transaction_ids),
                "refund_history_pages": refund_page_count,
                "verified_refund_count": len(refunded_transaction_ids),
            }

        persisted = await self._subscriptions.apply_verified_notification_event(
            event=recovered_event
        )
        return {
            "result": "reconciled",
            "status": recovered_event.subscription_status.value,
            "current_period_end": recovered_event.current_period_end.isoformat(),
            "cancel_at_period_end": recovered_event.cancel_at_period_end,
            "was_replayed": persisted["was_replayed"],
            "transaction_history_pages": history_page_count,
            "verified_transaction_count": len(transaction_ids),
            "refund_history_pages": refund_page_count,
            "verified_refund_count": len(refunded_transaction_ids),
        }
