from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from types import MappingProxyType
from typing import ClassVar
from uuid import UUID

from dang.billing.contracts import SubscriptionStatus
from dang.billing.google_play import (
    GooglePlayPurchaseVerifier,
    google_play_obfuscated_account_id,
    google_play_provider_subscription_id,
    google_play_purchase_token_fingerprint,
)
from dang.billing.google_play_rtdn import GooglePlayRtdnNotification, parse_rtdn_publish_time
from dang.integrations.supabase_rest import SupabaseRestClient


class GooglePlayRtdnProcessor:
    """Re-fetch authoritative Play state and apply it to a trusted tenant binding."""

    _TERMINAL_STATUS_BY_NOTIFICATION_TYPE: ClassVar[
        Mapping[int, SubscriptionStatus]
    ] = MappingProxyType(
        {
            12: SubscriptionStatus.CANCELED,
            13: SubscriptionStatus.EXPIRED,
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

    @staticmethod
    def _single_row(result: object, *, label: str) -> dict:
        if isinstance(result, list) and len(result) == 1 and isinstance(result[0], dict):
            return result[0]
        if isinstance(result, dict):
            return result
        raise ValueError(f"Google Play {label} lookup returned an ambiguous result")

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
            await self._process_replacement(notification, published_at)
            return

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
        self._validate_verified_event(event)
        if event.organization_id != organization_id:
            raise ValueError("Google Play verifier returned a mismatched organization")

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

    async def _process_replacement(
        self,
        notification: GooglePlayRtdnNotification,
        published_at: datetime,
    ) -> None:
        # RTDN contains only a purchase token. Google's verified resource, not
        # notification fields, supplies predecessor linkage and account binding.
        event = await self._verifier.verify_subscription(
            organization_id=None,
            package_name=notification.package_name,
            product_id=notification.subscription_id,
            purchase_token=notification.purchase_token,
        )
        self._validate_verified_event(event)

        predecessor_tokens = {
            token for token in (event.linked_purchase_token, event.expired_purchase_token)
            if token is not None
        }
        if len(predecessor_tokens) != 1:
            raise ValueError("Google Play replacement has no unique verified predecessor token")
        predecessor_token = next(iter(predecessor_tokens))
        predecessor_fingerprint = google_play_purchase_token_fingerprint(
            notification.package_name, predecessor_token
        )
        predecessor_result = await self._client.rpc(
            "resolve_google_play_token_predecessor",
            {"p_provider_token_fingerprint": predecessor_fingerprint},
        )
        predecessor = self._single_row(predecessor_result, label="predecessor")
        try:
            organization_id = UUID(str(predecessor["organization_id"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Google Play predecessor has no valid organization binding") from exc
        if organization_id.int == 0:
            raise ValueError("Google Play predecessor has an invalid organization binding")

        expected_account_id = google_play_obfuscated_account_id(organization_id)
        predecessor_expiry_raw = predecessor.get("current_period_end")
        if not isinstance(predecessor_expiry_raw, str):
            raise ValueError("Google Play predecessor has no verified expiry")
        try:
            predecessor_expiry = datetime.fromisoformat(predecessor_expiry_raw.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("Google Play predecessor expiry is invalid") from exc
        if predecessor_expiry.tzinfo is None:
            raise ValueError("Google Play predecessor expiry must include a timezone")
        supplied_account_ids = [
            value for value in (
                event.obfuscated_external_account_id,
                event.expired_obfuscated_external_account_id,
            ) if value is not None
        ]
        if not supplied_account_ids or any(value != expected_account_id for value in supplied_account_ids):
            raise ValueError("Google Play replacement account does not match the predecessor organization")

        # Deferred replacement keeps the old plan entitled until its verified
        # expiry. The successor is staged on the target plan as pending.
        active_items = [
            item for item in event.line_items
            if item.expiry_time is not None and item.expiry_time > datetime.now(UTC)
        ]
        if len(active_items) != 1:
            raise ValueError("Google Play replacement has no unique currently entitled line item")
        active_item = active_items[0]
        deferred_product = active_item.deferred_replacement_product_id
        deferred = deferred_product is not None
        target_product = deferred_product if deferred else active_item.product_id
        if not target_product:
            raise ValueError("Google Play replacement target product is missing")

        successor_subscription_id = google_play_provider_subscription_id(
            notification.package_name, target_product, notification.purchase_token
        )
        successor_fingerprint = google_play_purchase_token_fingerprint(
            notification.package_name, notification.purchase_token
        )
        event_id = f"rtdn-replacement:{notification.message_id}"
        status = "pending" if deferred else event.subscription_status.value
        current_period_end = active_item.expiry_time if deferred else event.current_period_end
        if current_period_end is None or event.subscription_status is None:
            raise ValueError("Google Play replacement returned incomplete entitlement state")
        payload_digest = hashlib.sha256(
            (
                f"{organization_id}:{target_product}:{successor_subscription_id}:"
                f"{status}:{current_period_end.isoformat()}:{deferred}:"
                f"{published_at.isoformat()}"
            ).encode()
        ).hexdigest()

        result = await self._client.rpc(
            "apply_google_play_subscription_replacement",
            {
                "p_organization_id": str(organization_id),
                "p_predecessor_token_fingerprint": predecessor_fingerprint,
                "p_successor_product_id": target_product,
                "p_successor_provider_subscription_id": successor_subscription_id,
                "p_successor_provider_event_id": event_id,
                "p_successor_status": status,
                "p_successor_current_period_end": current_period_end.isoformat(),
                "p_successor_cancel_at_period_end": False,
                "p_successor_payload_digest": payload_digest,
                "p_successor_token_fingerprint": successor_fingerprint,
                "p_event_published_at": published_at.isoformat(),
                "p_is_deferred": deferred,
                "p_predecessor_current_period_end": predecessor_expiry.astimezone(UTC).isoformat(),
            },
        )
        row = result[0] if isinstance(result, list) and len(result) == 1 else result
        if not isinstance(row, dict) or not row.get("subscription_id"):
            raise RuntimeError("Google Play replacement persistence returned an invalid response")

        # A replacement is a new Play purchase. Acknowledge only after the
        # entitlement transaction commits; Pub/Sub retries can safely replay
        # the transaction and retry acknowledgement if this outbound call fails.
        if not event.purchase_acknowledged:
            await self._verifier.acknowledge_subscription(
                product_id=target_product,
                purchase_token=notification.purchase_token,
            )

    @staticmethod
    def _validate_verified_event(event) -> None:
        if event is None or (
            event.provider != "google_play"
            or event.subscription_status is None
            or event.current_period_end is None
            or event.current_period_end.tzinfo is None
            or not event.provider_subscription_id
        ):
            raise ValueError("Google Play returned an incomplete RTDN subscription state")
