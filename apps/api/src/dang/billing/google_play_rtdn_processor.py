from __future__ import annotations

import hashlib
from dataclasses import replace
from uuid import UUID

from dang.billing.contracts import SubscriptionStatus
from dang.billing.google_play import (
    GooglePlayPurchaseVerifier,
    google_play_provider_subscription_id,
)
from dang.billing.google_play_rtdn import GooglePlayRtdnNotification, parse_rtdn_publish_time
from dang.integrations.supabase_rest import SupabaseRestClient


class GooglePlayRtdnProcessor:
    """Re-fetch authoritative Play state and apply it to an existing tenant binding."""

    _IMMEDIATE_TERMINAL_NOTIFICATION_TYPES = frozenset({12, 13})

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
        published_at = parse_rtdn_publish_time(notification.publish_time)

        provider_subscription_id = google_play_provider_subscription_id(
            notification.package_name,
            notification.subscription_id,
            notification.purchase_token,
        )
        bindings = await self._client.select_many(
            "organization_subscriptions",
            {
                "select": "organization_id",
                "provider": "eq.google_play",
                "provider_subscription_id": f"eq.{provider_subscription_id}",
                "limit": "1",
            },
            max_rows=1,
        )
        if not bindings:
            raise ValueError("RTDN purchase is not linked to an organization")
        organization_id = UUID(str(bindings[0]["organization_id"]))

        event = await self._verifier.verify_subscription(
            organization_id=organization_id,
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

        # Google RTDN types 12 (REVOKED) and 13 (EXPIRED) are terminal
        # entitlement events. The SQL function also orders them against
        # every other event using Pub/Sub publishTime under a row lock.
        if notification.notification_type in self._IMMEDIATE_TERMINAL_NOTIFICATION_TYPES:
            event = replace(
                event,
                event_id=f"rtdn-message:{notification.message_id}",
                event_type="subscription_expired",
                subscription_status=SubscriptionStatus.EXPIRED,
                cancel_at_period_end=False,
            )

        expiry = event.current_period_end.isoformat()
        payload_digest = hashlib.sha256(
            (
                f"{notification.subscription_id}:{event.subscription_status.value}:"
                f"{expiry}:{event.cancel_at_period_end}:{published_at.isoformat()}"
            ).encode()
        ).hexdigest()
        result = await self._client.rpc(
            "apply_google_play_rtdn",
            {
                "p_product_id": notification.subscription_id,
                "p_provider_subscription_id": event.provider_subscription_id,
                "p_provider_event_id": event.event_id,
                "p_subscription_status": event.subscription_status.value,
                "p_current_period_end": expiry,
                "p_cancel_at_period_end": event.cancel_at_period_end,
                "p_payload_digest": payload_digest,
                "p_event_published_at": published_at.isoformat(),
            },
        )
        row = result[0] if isinstance(result, list) and len(result) == 1 else result
        if not isinstance(row, dict) or not row.get("subscription_id"):
            raise RuntimeError("Google Play RTDN persistence returned an invalid response")
