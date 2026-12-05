from __future__ import annotations

import hashlib
from datetime import datetime
from uuid import UUID

import httpx

from dang.billing.apple_storekit import (
    ApplePurchaseVerificationRejectedError,
    AppleStoreKitPurchaseVerifier,
)
from dang.billing.contracts import SubscriptionStatus, VerifiedProviderEvent
from dang.integrations.supabase_rest import SupabaseRestClient


class AppleSubscriptionConflictError(RuntimeError):
    """The Apple original transaction is already linked to another organization."""


class AppleSubscriptionUnavailableError(RuntimeError):
    """Apple verification or subscription persistence could not complete."""


class AppleStoreKitSubscriptionService:
    """Verify a StoreKit transaction and atomically attach it to an organization."""

    def __init__(
        self,
        *,
        client: SupabaseRestClient,
        verifier: AppleStoreKitPurchaseVerifier,
    ) -> None:
        self._client = client
        self._verifier = verifier

    async def activate(
        self,
        *,
        organization_id: UUID,
        signed_transaction_jws: str,
        access_token: str,
    ) -> dict[str, object]:
        if not access_token or any(char.isspace() for char in access_token):
            raise ValueError("A verified user access token is required")
        if not signed_transaction_jws or len(signed_transaction_jws) > 32_768:
            raise ValueError("A bounded signed StoreKit transaction is required")

        event = await self._verifier.verify_subscription(
            organization_id=organization_id,
            signed_transaction_jws=signed_transaction_jws,
        )
        if (
            event.provider != "apple_iap"
            or event.organization_id != organization_id
            or event.subscription_status is None
            or not event.product_id
            or not event.provider_subscription_id
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple verifier returned an invalid subscription event"
            )
        if (
            event.current_period_end is None
            or event.current_period_end.tzinfo is None
            or event.provider_event_at is None
            or event.provider_event_at.tzinfo is None
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple verifier did not return timezone-aware signed event timestamps"
            )

        digest_material = "|".join((
            event.product_id,
            event.provider_subscription_id,
            event.event_id,
            event.current_period_end.isoformat(),
            str(event.cancel_at_period_end),
            event.provider_event_at.isoformat(),
        ))
        payload_digest = hashlib.sha256(digest_material.encode("utf-8")).hexdigest()
        try:
            result = await self._client.rpc(
                "apply_apple_subscription",
                {
                    "p_organization_id": str(organization_id),
                    "p_product_id": event.product_id,
                    "p_provider_subscription_id": event.provider_subscription_id,
                    "p_provider_event_id": event.event_id,
                    "p_subscription_status": event.subscription_status.value,
                    "p_current_period_end": event.current_period_end.isoformat(),
                    "p_provider_event_at": event.provider_event_at.isoformat(),
                    "p_cancel_at_period_end": event.cancel_at_period_end,
                    "p_payload_digest": payload_digest,
                },
                # Persistence uses the trusted service-role client only after
                # the API has authenticated the caller and verified Apple's JWS.
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 409:
                raise AppleSubscriptionConflictError(
                    "Apple subscription is already linked to another organization"
                ) from exc
            if exc.response.status_code in {400, 404}:
                raise ApplePurchaseVerificationRejectedError(
                    "Apple product is not mapped to an active DANG plan"
                ) from exc
            raise AppleSubscriptionUnavailableError(
                "Apple subscription persistence failed"
            ) from exc
        except (httpx.HTTPError, RuntimeError, ValueError, TypeError) as exc:
            raise AppleSubscriptionUnavailableError(
                "Apple subscription service is unavailable"
            ) from exc

        row = result[0] if isinstance(result, list) and len(result) == 1 else result
        if not isinstance(row, dict):
            raise AppleSubscriptionUnavailableError(
                "Apple subscription RPC returned an invalid response"
            )
        try:
            subscription_id = UUID(str(row["subscription_id"]))
            plan_id = UUID(str(row["plan_id"]))
            status = SubscriptionStatus(str(row["subscription_status"]))
            period_end = datetime.fromisoformat(str(row["current_period_end"]))
            cancel_at_period_end = row["cancel_at_period_end"]
            replayed = row["was_replayed"]
        except (KeyError, TypeError, ValueError) as exc:
            raise AppleSubscriptionUnavailableError(
                "Apple subscription RPC returned invalid fields"
            ) from exc
        if (
            period_end.tzinfo is None
            or not isinstance(cancel_at_period_end, bool)
            or not isinstance(replayed, bool)
            or period_end < event.current_period_end
        ):
            raise AppleSubscriptionUnavailableError(
                "Persisted Apple subscription does not match verified transaction state"
            )

        return {
            "subscription_id": str(subscription_id),
            "plan_id": str(plan_id),
            "status": status.value,
            "current_period_end": period_end.isoformat(),
            "cancel_at_period_end": cancel_at_period_end,
            "was_replayed": replayed,
        }

    @property
    def verifier(self) -> AppleStoreKitPurchaseVerifier:
        return self._verifier

    async def apply_verified_notification_event(
        self,
        *,
        event: VerifiedProviderEvent,
    ) -> dict[str, object]:
        """Persist a transaction verified from Apple's server notification using service role."""
        if (
            event.provider != "apple_iap"
            or event.organization_id is None
            or event.subscription_status is None
            or not event.product_id
            or not event.provider_subscription_id
            or event.current_period_end is None
            or event.current_period_end.tzinfo is None
            or event.provider_event_at is None
            or event.provider_event_at.tzinfo is None
        ):
            raise ApplePurchaseVerificationRejectedError(
                "Apple notification produced an incomplete subscription event"
            )
        digest_material = "|".join((
            event.product_id,
            event.provider_subscription_id,
            event.event_id,
            event.current_period_end.isoformat(),
            str(event.cancel_at_period_end),
            event.provider_event_at.isoformat(),
        ))
        payload_digest = hashlib.sha256(digest_material.encode("utf-8")).hexdigest()
        try:
            result = await self._client.rpc(
                "apply_apple_subscription",
                {
                    "p_organization_id": str(event.organization_id),
                    "p_product_id": event.product_id,
                    "p_provider_subscription_id": event.provider_subscription_id,
                    "p_provider_event_id": event.event_id,
                    "p_subscription_status": event.subscription_status.value,
                    "p_current_period_end": event.current_period_end.isoformat(),
                    "p_provider_event_at": event.provider_event_at.isoformat(),
                    "p_cancel_at_period_end": event.cancel_at_period_end,
                    "p_payload_digest": payload_digest,
                },
            )
        except (httpx.HTTPError, RuntimeError, ValueError, TypeError) as exc:
            raise AppleSubscriptionUnavailableError(
                "Apple notification persistence is unavailable"
            ) from exc
        row = result[0] if isinstance(result, list) and len(result) == 1 else result
        if (
            not isinstance(row, dict)
            or not row.get("subscription_id")
            or not isinstance(row.get("subscription_status"), str)
            or not isinstance(row.get("was_replayed"), bool)
        ):
            raise AppleSubscriptionUnavailableError(
                "Apple notification RPC returned an invalid response"
            )
        return {
            "subscription_id": str(row["subscription_id"]),
            "status": row["subscription_status"],
            "was_replayed": row["was_replayed"],
        }
