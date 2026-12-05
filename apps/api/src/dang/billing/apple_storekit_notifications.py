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
        "DID_RENEW",
        "EXPIRED",
        "REFUND",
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
        if not isinstance(verified, tuple) or len(verified) != 3:
            raise ApplePurchaseVerificationRejectedError(
                "Apple verifier did not return authenticated renewal information"
            )
        notification, signed_transaction, renewal_info = verified
        notification_type = getattr(notification, "rawNotificationType", None)
        if not isinstance(notification_type, str) or not notification_type:
            raise ApplePurchaseVerificationRejectedError(
                "Apple notification type is missing"
            )

        if notification_type == "TEST":
            return {"result": "test_notification"}
        if notification_type not in self._SUPPORTED_TYPES:
            return {"result": "ignored_notification"}
        if renewal_info is None:
            raise ApplePurchaseVerificationRejectedError(
                "Apple subscription notification has no verified renewal information"
            )
        auto_renew_status = getattr(renewal_info, "autoRenewStatus", None)
        auto_renew_status = getattr(auto_renew_status, "value", auto_renew_status)
        if isinstance(auto_renew_status, bool) or auto_renew_status not in (0, 1):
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
        expected_status = {
            "SUBSCRIBED": SubscriptionStatus.ACTIVE,
            "DID_RENEW": SubscriptionStatus.ACTIVE,
            "EXPIRED": SubscriptionStatus.EXPIRED,
            "REFUND": SubscriptionStatus.CANCELED,
            "REVOKE": SubscriptionStatus.CANCELED,
        }.get(notification_type)
        if expected_status is not None and event.subscription_status != expected_status:
            raise ApplePurchaseVerificationRejectedError(
                "Apple notification type conflicts with its signed transaction state"
            )

        # Every handled event belongs to an auto-renewable subscription.
        # Reconcile the renewal preference from the authenticated renewal JWS,
        # rather than the transaction verifier's default value (False).
        event = replace(
            event,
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
