from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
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


class AppleStoreNotificationProcessor:
    """Verify App Store Server Notifications V2 and reconcile known entitlement events."""

    _SUPPORTED_TYPES = frozenset({
        "SUBSCRIBED",
        "DID_CHANGE_RENEWAL_STATUS",
        "DID_CHANGE_RENEWAL_PREF",
        "DID_FAIL_TO_RENEW",
        "DID_RECOVER",
        "DID_RENEW",
        "GRACE_PERIOD_EXPIRED",
        "EXPIRED",
        "REFUND",
        "REFUND_REVERSED",
        "REVOKE",
    })

    def __init__(
        self,
        *,
        verifier: AppleStoreKitPurchaseVerifier,
        subscriptions: AppleStoreKitSubscriptionService,
        client: SupabaseRestClient,
    ) -> None:
        self._verifier = verifier
        self._subscriptions = subscriptions
        self._client = client

    async def __call__(self, signed_payload: str) -> dict[str, str]:
        verified = await self._verifier.verify_notification(signed_payload)
        if not isinstance(verified, tuple) or len(verified) != 4:
            raise ApplePurchaseVerificationRejectedError(
                "Apple verifier did not return authenticated subscription status"
            )
        notification, signed_transaction, renewal_info, apple_status = verified
        notification_type = getattr(notification, "rawNotificationType", None)
        if not isinstance(notification_type, str) or not notification_type:
            raise ApplePurchaseVerificationRejectedError(
                "Apple notification type is missing"
            )

        if notification_type == "TEST":
            return {"result": "test_notification"}
        if notification_type not in self._SUPPORTED_TYPES:
            return {"result": "ignored_notification"}
        if (
            renewal_info is None
            or isinstance(apple_status, bool)
            or not isinstance(apple_status, int)
            or apple_status not in {1, 2, 3, 4, 5}
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple subscription notification is missing verified status or renewal information"
            )
        auto_renew_status = getattr(renewal_info, "autoRenewStatus", None)
        auto_renew_status = getattr(auto_renew_status, "value", auto_renew_status)
        if (
            isinstance(auto_renew_status, bool)
            or not isinstance(auto_renew_status, int)
            or auto_renew_status not in (0, 1)
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple verified renewal information has an invalid auto-renew status"
            )

        # Apple defines the outer notification signedDate as the timestamp of
        # the signed state snapshot and explicitly requires it for ordering
        # multiple notifications for the same transaction. The nested
        # transaction/renewal signedDate values are not notification ordering.
        notification_uuid = getattr(notification, "notificationUUID", None)
        notification_signed_date_ms = getattr(notification, "signedDate", None)
        if (
            not isinstance(notification_uuid, str)
            or not notification_uuid
            or len(notification_uuid) > 200
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple notification has no valid notification identifier"
            )
        if (
            isinstance(notification_signed_date_ms, bool)
            or not isinstance(notification_signed_date_ms, int)
            or notification_signed_date_ms <= 0
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple notification has no valid signed date"
            )
        try:
            provider_event_at = datetime.fromtimestamp(
                notification_signed_date_ms / 1000, tz=UTC
            )
        except (OverflowError, OSError, ValueError) as exc:
            raise ApplePurchaseVerificationRejectedError(
                "Apple notification signed date is outside the supported range"
            ) from exc

        if signed_transaction is None:
            raise ApplePurchaseVerificationRejectedError(
                "Apple subscription notification has no signed transaction"
            )
        signed_transaction_jws, transaction = signed_transaction
        original_transaction_id = getattr(transaction, "originalTransactionId", None)
        if (
            not isinstance(original_transaction_id, str)
            or not original_transaction_id.isdigit()
            or len(original_transaction_id) > 64
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple notification original transaction ID is invalid"
            )

        renewal_original_transaction_id = getattr(renewal_info, "originalTransactionId", None)
        if renewal_original_transaction_id != original_transaction_id:
            raise ApplePurchaseVerificationRejectedError(
                "Apple signed renewal information does not match the signed transaction"
            )

        provider_subscription_id = f"apple-subscription:{original_transaction_id}"
        try:
            binding = await self._client.rpc(
                "resolve_apple_subscription_binding",
                {"p_provider_subscription_id": provider_subscription_id},
            )
        except Exception as exc:
            raise AppleSubscriptionUnavailableError(
                "Apple subscription binding lookup is unavailable"
            ) from exc
        try:
            organization_id = UUID(str(binding))
        except (TypeError, ValueError) as exc:
            raise AppleSubscriptionUnavailableError(
                "Apple notification is not linked to an organization subscription"
            ) from exc
        if organization_id.int == 0:
            raise AppleSubscriptionUnavailableError(
                "Apple notification is not linked to an organization subscription"
            )

        event = await self._verifier.verify_subscription(
            organization_id=organization_id,
            signed_transaction_jws=signed_transaction_jws,
        )
        status_by_apple_value = {
            1: SubscriptionStatus.ACTIVE,
            2: SubscriptionStatus.EXPIRED,
            3: SubscriptionStatus.PAST_DUE,
            4: SubscriptionStatus.GRACE_PERIOD,
            5: SubscriptionStatus.CANCELED,
        }
        allowed_apple_statuses = {
            "SUBSCRIBED": {1},
            "DID_CHANGE_RENEWAL_STATUS": {1, 2},
            "DID_CHANGE_RENEWAL_PREF": {1},
            "DID_FAIL_TO_RENEW": {3, 4},
            "DID_RECOVER": {1},
            "DID_RENEW": {1},
            "GRACE_PERIOD_EXPIRED": {3},
            "EXPIRED": {2},
            "REFUND": {5},
            "REFUND_REVERSED": {1, 2},
            "REVOKE": {5},
        }
        if apple_status not in allowed_apple_statuses[notification_type]:
            raise ApplePurchaseVerificationRejectedError(
                "Apple notification type conflicts with its signed subscription status"
            )

        current_period_end = event.current_period_end
        grace_period_expires_ms = getattr(renewal_info, "gracePeriodExpiresDate", None)
        if apple_status == 4 and grace_period_expires_ms is None:
            raise ApplePurchaseVerificationRejectedError(
                "Apple grace-period status has no valid grace-period expiry"
            )
        if apple_status in {3, 4} and grace_period_expires_ms is not None:
            if (
                isinstance(grace_period_expires_ms, bool)
                or not isinstance(grace_period_expires_ms, int)
                or grace_period_expires_ms <= 0
            ):
                raise ApplePurchaseVerificationRejectedError(
                    "Apple grace-period expiry is invalid"
                )
            try:
                current_period_end = datetime.fromtimestamp(
                    grace_period_expires_ms / 1000, tz=UTC
                )
            except (OverflowError, OSError, ValueError) as exc:
                raise ApplePurchaseVerificationRejectedError(
                    "Apple grace-period expiry is outside the supported timestamp range"
                ) from exc

        # Apple signed status is the entitlement authority; renewal preference
        # remains a separate property and never grants or removes entitlement.
        event = replace(
            event,
            subscription_status=status_by_apple_value[apple_status],
            current_period_end=current_period_end,
            cancel_at_period_end=(auto_renew_status == 0),
        )

        # A unique notification UUID gives each signed provider event its own
        # idempotency key; apple_last_event_at prevents older snapshots winning.
        event = replace(
            event,
            event_id=f"apple-notification:{notification_uuid}",
            provider_event_at=provider_event_at,
        )

        await self._subscriptions.apply_verified_notification_event(event=event)
        return {"result": "processed"}
