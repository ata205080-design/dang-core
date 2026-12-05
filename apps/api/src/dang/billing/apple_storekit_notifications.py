from __future__ import annotations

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
        notification, signed_transaction = await self._verifier.verify_notification(
            signed_payload
        )
        notification_type = getattr(notification, "rawNotificationType", None)
        if not isinstance(notification_type, str) or not notification_type:
            raise ApplePurchaseVerificationRejectedError(
                "Apple notification type is missing"
            )

        if notification_type == "TEST":
            return {"result": "test_notification"}
        if notification_type not in self._SUPPORTED_TYPES:
            return {"result": "ignored_notification"}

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
        }[notification_type]
        if event.subscription_status != expected_status:
            raise ApplePurchaseVerificationRejectedError(
                "Apple notification type conflicts with its signed transaction state"
            )

        await self._subscriptions.apply_verified_notification_event(event=event)
        return {"result": "processed"}
