from __future__ import annotations

import hashlib
from uuid import UUID

from dang.billing.google_play import GooglePlayPurchaseVerifier
from dang.billing.google_play_rtdn import GooglePlayRtdnNotification
from dang.integrations.supabase_rest import SupabaseRestClient


class GooglePlayRtdnProcessor:
    """Re-fetch authoritative Play state and apply it to an existing tenant binding."""

    def __init__(
        self,
        *,
        package_name: str,
        verifier: GooglePlayPurchaseVerifier,
        client: SupabaseRestClient,
    ) -> None:
        if not package_name or "." not in package_name:
            raise ValueError("A valid Google Play package name is required")
        self._package_name = package_name
        self._verifier = verifier
        self._client = client

    async def __call__(self, notification: GooglePlayRtdnNotification) -> None:
        if notification.package_name != self._package_name:
            raise ValueError("RTDN package does not match this application")

        # The organization is resolved inside a service-role-only SQL RPC from
        # the stable, token-derived provider subscription ID. This sentinel is
        # never persisted and is not treated as tenant identity.
        event = await self._verifier.verify_subscription(
            organization_id=UUID(int=0),
            package_name=notification.package_name,
            product_id=notification.subscription_id,
            purchase_token=notification.purchase_token,
        )
        if (
            event.provider != "google_play"
            or event.subscription_status is None
            or event.current_period_end is None
            or event.current_period_end.tzinfo is None
            or not event.provider_subscription_id
        ):
            raise ValueError("Google Play returned an incomplete RTDN subscription state")

        expiry = event.current_period_end.isoformat()
        payload_digest = hashlib.sha256(
            f"{notification.subscription_id}:{event.subscription_status.value}:{expiry}".encode()
        ).hexdigest()

        result = await self._client.rpc(
            "apply_google_play_rtdn",
            {
                "p_product_id": notification.subscription_id,
                "p_provider_subscription_id": event.provider_subscription_id,
                "p_provider_event_id": event.event_id,
                "p_subscription_status": event.subscription_status.value,
                "p_current_period_end": expiry,
                "p_payload_digest": payload_digest,
            },
        )
        row = result[0] if isinstance(result, list) and len(result) == 1 else result
        if not isinstance(row, dict) or not row.get("subscription_id"):
            raise RuntimeError("Google Play RTDN persistence returned an invalid response")
