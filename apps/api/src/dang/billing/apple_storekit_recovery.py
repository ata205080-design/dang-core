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
        if (
            event.provider != "apple_iap"
            or event.organization_id != organization_id
            or event.provider_subscription_id
            != f"apple-subscription:{original_transaction_id}"
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple signed transaction does not match the requested subscription"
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
        }
