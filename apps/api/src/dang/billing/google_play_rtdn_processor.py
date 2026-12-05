from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import ClassVar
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

    _TERMINAL_STATUS_BY_NOTIFICATION_TYPE: ClassVar[
        Mapping[int, SubscriptionStatus]
    ] = MappingProxyType(
        {
            12: SubscriptionStatus.CANCELED,  # REVOKED
            13: SubscriptionStatus.EXPIRED,  # EXPIRED
        }
    )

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
        organization_binding = await self._client.rpc(
            "resolve_google_play_subscription_binding",
            {
                "p_product_id": notification.subscription_id,
                "p_provider_subscription_id": provider_subscription_id,
            },
        )
        if organization_binding is None:
            raise ValueError("RTDN purchase is not linked to an organization")
        try:
            organization_id = UUID(str(organization_binding))
        except (TypeError, ValueError) as exc:
            raise RuntimeError("Google Play subscription binding returned an invalid organization") from exc
        if organization_id.int == 0:
            raise RuntimeError("Google Play subscription binding returned an invalid organization")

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

        # REVOKED and EXPIRED both terminate entitlement immediately, but
        # retain distinct canonical states for audit and support workflows.
        # SQL orders them against every other event using Pub/Sub publishTime.
        terminal_status = self._TERMINAL_STATUS_BY_NOTIFICATION_TYPE.get(
            notification.notification_type
        )
        if terminal_status is not None:
            event = replace(
                event,
                event_id=f"rtdn-message:{notification.message_id}",
                event_type=f"subscription_{terminal_status.value}",
                subscription_status=terminal_status,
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
