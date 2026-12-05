from __future__ import annotations

import hashlib
from datetime import datetime
from uuid import UUID

import httpx

from dang.billing.contracts import SubscriptionStatus, subscription_entitled
from dang.billing.google_play import (
    GooglePlayPurchaseVerifier,
    PurchaseVerificationRejectedError,
    google_play_purchase_token_fingerprint,
)
from dang.integrations.supabase_rest import SupabaseRestClient


class GooglePlaySubscriptionConflictError(RuntimeError):
    """The purchase is already associated with a different organization."""


class GooglePlaySubscriptionUnavailableError(RuntimeError):
    """Purchase verification or subscription persistence could not complete."""


class GooglePlaySubscriptionService:
    """Verify a Play purchase and atomically attach its entitlement to an organization."""

    def __init__(
        self,
        *,
        client: SupabaseRestClient,
        verifier: GooglePlayPurchaseVerifier,
    ) -> None:
        self._client = client
        self._verifier = verifier

    async def activate(
        self,
        *,
        organization_id: UUID,
        package_name: str,
        product_id: str,
        purchase_token: str,
        access_token: str,
    ) -> dict:
        if not access_token or any(char.isspace() for char in access_token):
            raise ValueError("A verified user access token is required")
        if not purchase_token or len(purchase_token) > 4096:
            raise ValueError("A valid purchase token is required")

        try:
            event = await self._verifier.verify_subscription(
                organization_id=organization_id,
                package_name=package_name,
                product_id=product_id,
                purchase_token=purchase_token,
            )
            if (
                event.provider != "google_play"
                or event.organization_id != organization_id
                or event.subscription_status is None
                or not event.provider_subscription_id
            ):
                raise PurchaseVerificationRejectedError("Google Play verifier returned an invalid event")
            if event.current_period_end is None or event.current_period_end.tzinfo is None:
                raise PurchaseVerificationRejectedError(
                    "Google Play verifier did not return a timezone-aware expiry"
                )

            cancel_at_period_end = event.cancel_at_period_end
            payload_digest = hashlib.sha256(
                (
                    f"{product_id}:{event.subscription_status.value}:"
                    f"{event.current_period_end.isoformat()}:{cancel_at_period_end}"
                ).encode()
            ).hexdigest()
            result = await self._client.rpc(
                "apply_google_play_subscription",
                {
                    "p_organization_id": str(organization_id),
                    "p_product_id": product_id,
                    "p_provider_subscription_id": event.provider_subscription_id,
                    "p_provider_event_id": event.event_id,
                    "p_subscription_status": event.subscription_status.value,
                    "p_current_period_end": event.current_period_end.isoformat(),
                    "p_cancel_at_period_end": cancel_at_period_end,
                    "p_payload_digest": payload_digest,
                    "p_provider_token_fingerprint": google_play_purchase_token_fingerprint(
                        package_name, purchase_token
                    ),
                },
                access_token=None,
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 409:
                raise GooglePlaySubscriptionConflictError(
                    "Purchase is already linked to another organization"
                ) from exc
            if exc.response.status_code in {400, 404}:
                raise PurchaseVerificationRejectedError(
                    "Google Play product is not configured for this application"
                ) from exc
            raise GooglePlaySubscriptionUnavailableError("Subscription persistence failed") from exc
        except (httpx.HTTPError, RuntimeError) as exc:
            raise GooglePlaySubscriptionUnavailableError(
                "Google Play subscription service is unavailable"
            ) from exc

        row = result[0] if isinstance(result, list) and len(result) == 1 else result
        if not isinstance(row, dict):
            raise GooglePlaySubscriptionUnavailableError("Subscription RPC returned an invalid response")
        try:
            subscription_uuid = UUID(str(row["subscription_id"]))
            plan_uuid = UUID(str(row["plan_id"]))
            subscription_status = SubscriptionStatus(str(row["subscription_status"]))
            period_end = datetime.fromisoformat(str(row["current_period_end"]))
            replayed = row["was_replayed"]
            persisted_cancel_at_period_end = row["cancel_at_period_end"]
        except (KeyError, TypeError, ValueError) as exc:
            raise GooglePlaySubscriptionUnavailableError("Subscription RPC returned invalid fields") from exc
        if (
            period_end.tzinfo is None
            or not isinstance(replayed, bool)
            or not isinstance(persisted_cancel_at_period_end, bool)
            or persisted_cancel_at_period_end != cancel_at_period_end
            or subscription_status != event.subscription_status
            or period_end > event.current_period_end
        ):
            raise GooglePlaySubscriptionUnavailableError(
                "Subscription RPC state does not match authoritative Google Play verification"
            )

        if not event.purchase_acknowledged and subscription_entitled(event.subscription_status):
            try:
                await self._verifier.acknowledge_subscription(
                    product_id=product_id,
                    purchase_token=purchase_token,
                )
            except (httpx.HTTPError, RuntimeError, ValueError) as exc:
                raise GooglePlaySubscriptionUnavailableError(
                    "Purchase was recorded but Google Play acknowledgement is pending"
                ) from exc

        return {
            "subscription_id": str(subscription_uuid),
            "plan_id": str(plan_uuid),
            "status": subscription_status.value,
            "current_period_end": period_end.isoformat(),
            "cancel_at_period_end": persisted_cancel_at_period_end,
            "was_replayed": replayed,
        }
