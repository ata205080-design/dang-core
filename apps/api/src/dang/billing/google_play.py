from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, ClassVar
from urllib.parse import quote
from uuid import UUID

import httpx

from dang.billing.contracts import SubscriptionStatus, VerifiedProviderEvent


class PurchaseVerificationRejectedError(ValueError):
    """Google Play confirmed that a purchase token or product is not valid."""


class PurchaseVerificationUnavailableError(RuntimeError):
    """Google Play verification could not be completed safely."""


AccessTokenProvider = Callable[[], Awaitable[str]]


def google_play_obfuscated_account_id(organization_id: UUID) -> str:
    """Return the stable, non-PII account binding required by Play Billing."""
    return hashlib.sha256(f"dang-org:{organization_id}".encode()).hexdigest()


def google_play_purchase_token_fingerprint(package_name: str, purchase_token: str) -> str:
    """Return a versioned, product-independent fingerprint for a Play token.

    Length-prefixing prevents ambiguous concatenations. The raw token is never
    included in the returned value and must remain transient in callers.
    """
    if not package_name or package_name.strip() != package_name or "." not in package_name:
        raise ValueError("A valid Android application package name is required")
    if (
        not purchase_token
        or len(purchase_token) > 4096
        or any(char.isspace() for char in purchase_token)
    ):
        raise ValueError("A valid Google Play purchase token is required")

    package_bytes = package_name.encode("utf-8")
    token_bytes = purchase_token.encode("utf-8")
    encoded = (
        len(package_bytes).to_bytes(4, "big")
        + package_bytes
        + len(token_bytes).to_bytes(4, "big")
        + token_bytes
    )
    return f"play-token:v1:{hashlib.sha256(encoded).hexdigest()}"


def google_play_provider_subscription_id(
    package_name: str, product_id: str, purchase_token: str
) -> str:
    """Create a stable provider reference without storing the raw purchase token."""
    digest = hashlib.sha256(
        f"{package_name}:{product_id}:{purchase_token}".encode()
    ).hexdigest()
    return f"play-subscription:{digest}"


class GooglePlayPurchaseVerifier:
    """Verify Android subscriptions against Google Play Developer API v3.

    Purchase tokens are used only for the outbound verification request and are
    never logged, returned, or persisted by this adapter.
    """

    _SCOPE = "https://www.googleapis.com/auth/androidpublisher"
    _STATE_MAP: ClassVar[dict[str, SubscriptionStatus]] = {
        "SUBSCRIPTION_STATE_ACTIVE": SubscriptionStatus.ACTIVE,
        "SUBSCRIPTION_STATE_IN_GRACE_PERIOD": SubscriptionStatus.GRACE_PERIOD,
        "SUBSCRIPTION_STATE_CANCELED": SubscriptionStatus.ACTIVE,
        "SUBSCRIPTION_STATE_PENDING": SubscriptionStatus.PENDING,
        "SUBSCRIPTION_STATE_PAUSED": SubscriptionStatus.SUSPENDED,
        "SUBSCRIPTION_STATE_ON_HOLD": SubscriptionStatus.PAST_DUE,
        "SUBSCRIPTION_STATE_EXPIRED": SubscriptionStatus.EXPIRED,
    }

    def __init__(
        self,
        *,
        package_name: str,
        access_token_provider: AccessTokenProvider,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        if not package_name or package_name.strip() != package_name or "." not in package_name:
            raise ValueError("A valid Android application package name is required")
        if not 1 <= timeout_seconds <= 30:
            raise ValueError("Google Play timeout must be between 1 and 30 seconds")
        self._package_name = package_name
        self._access_token_provider = access_token_provider
        self._transport = transport
        self._timeout = httpx.Timeout(timeout_seconds, connect=min(timeout_seconds, 5))

    async def verify_subscription(
        self,
        *,
        organization_id: UUID,
        package_name: str,
        product_id: str,
        purchase_token: str,
    ) -> VerifiedProviderEvent:
        if package_name != self._package_name:
            raise PurchaseVerificationRejectedError("Purchase package does not match this application")
        if not product_id or len(product_id) > 200:
            raise ValueError("A valid Google Play product ID is required")
        if not purchase_token or len(purchase_token) > 4096 or any(c.isspace() for c in purchase_token):
            raise ValueError("A valid Google Play purchase token is required")

        try:
            access_token = await self._access_token_provider()
            if not access_token or any(c.isspace() for c in access_token):
                raise PurchaseVerificationUnavailableError("Google Play credentials are unavailable")
            url = (
                "https://androidpublisher.googleapis.com/androidpublisher/v3/"
                f"applications/{quote(self._package_name, safe='')}/purchases/"
                f"subscriptionsv2/tokens/{quote(purchase_token, safe='')}"
            )
            async with httpx.AsyncClient(
                timeout=self._timeout,
                transport=self._transport,
                follow_redirects=False,
            ) as client:
                response = await client.get(
                    url,
                    headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
                )
            if response.status_code in {400, 404}:
                raise PurchaseVerificationRejectedError("Google Play purchase could not be verified")
            if response.status_code != 200:
                raise PurchaseVerificationUnavailableError("Google Play verification is unavailable")
            payload = response.json()
        except PurchaseVerificationRejectedError:
            raise
        except PurchaseVerificationUnavailableError:
            raise
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise PurchaseVerificationUnavailableError(
                "Google Play verification is unavailable"
            ) from exc

        if not isinstance(payload, dict):
            raise PurchaseVerificationRejectedError("Google Play returned an invalid purchase")
        account_identifiers = payload.get("externalAccountIdentifiers")
        if (
            not isinstance(account_identifiers, dict)
            or account_identifiers.get("obfuscatedExternalAccountId")
            != google_play_obfuscated_account_id(organization_id)
        ):
            raise PurchaseVerificationRejectedError(
                "Google Play purchase is not bound to this organization"
            )

        line_items = payload.get("lineItems")
        if not isinstance(line_items, list):
            raise PurchaseVerificationRejectedError("Google Play returned no subscription line items")
        matching = [
            item for item in line_items
            if isinstance(item, dict) and item.get("productId") == product_id
        ]
        if len(matching) != 1:
            raise PurchaseVerificationRejectedError("Purchased product does not match the requested product")

        try:
            expiry = datetime.fromisoformat(str(matching[0]["expiryTime"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise PurchaseVerificationRejectedError("Google Play returned an invalid expiry time") from exc
        if expiry.tzinfo is None:
            raise PurchaseVerificationRejectedError("Google Play expiry time must include a timezone")

        subscription_state = payload.get("subscriptionState")
        status = self._STATE_MAP.get(subscription_state)
        if status is None:
            raise PurchaseVerificationRejectedError("Google Play subscription state is unsupported")
        if expiry.astimezone(UTC) <= datetime.now(UTC):
            status = SubscriptionStatus.EXPIRED
        cancel_at_period_end = subscription_state == "SUBSCRIPTION_STATE_CANCELED"

        provider_subscription_id = google_play_provider_subscription_id(
            self._package_name, product_id, purchase_token
        )
        verified_expiry = expiry.astimezone(UTC)
        event_digest = hashlib.sha256(
            f"{provider_subscription_id}:{status.value}:{verified_expiry.isoformat()}:{cancel_at_period_end}".encode()
        ).hexdigest()
        return VerifiedProviderEvent(
            provider="google_play",
            event_id=f"purchase-event:{event_digest}",
            event_type=f"subscription_{status.value}",
            organization_id=organization_id,
            subscription_status=status,
            current_period_end=verified_expiry,
            provider_subscription_id=provider_subscription_id,
            cancel_at_period_end=cancel_at_period_end,
            purchase_acknowledged=(
                payload.get("acknowledgementState")
                == "ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED"
            ),
        )


    async def acknowledge_subscription(
        self, *, product_id: str, purchase_token: str
    ) -> None:
        if not product_id or len(product_id) > 200:
            raise ValueError("A valid Google Play product ID is required")
        if not purchase_token or len(purchase_token) > 4096:
            raise ValueError("A valid Google Play purchase token is required")

        try:
            access_token = await self._access_token_provider()
            if not access_token or any(char.isspace() for char in access_token):
                raise PurchaseVerificationUnavailableError(
                    "Google Play credentials are unavailable"
                )
            url = (
                "https://androidpublisher.googleapis.com/androidpublisher/v3/"
                f"applications/{quote(self._package_name, safe='')}/"
                f"purchases/subscriptions/{quote(product_id, safe='')}/"
                f"tokens/{quote(purchase_token, safe='')}:acknowledge"
            )
            async with httpx.AsyncClient(
                timeout=self._timeout,
                transport=self._transport,
                follow_redirects=False,
            ) as client:
                for attempt in range(3):
                    response = await client.post(
                        url,
                        headers={
                            "Authorization": f"Bearer {access_token}",
                            "Accept": "application/json",
                        },
                        json={},
                    )
                    if response.status_code in {200, 204}:
                        return
                    if response.status_code in {400, 404, 410}:
                        raise PurchaseVerificationRejectedError(
                            "Google Play rejected purchase acknowledgement"
                        )
                    if response.status_code in {408, 409, 429} or 500 <= response.status_code < 600:
                        if attempt < 2:
                            retry_after = response.headers.get("Retry-After")
                            try:
                                delay = float(retry_after) if retry_after else 0.1 * (2 ** attempt)
                            except ValueError:
                                delay = 0.1 * (2 ** attempt)
                            await asyncio.sleep(min(max(delay, 0.0), 2.0))
                            continue
                        raise PurchaseVerificationUnavailableError(
                            "Google Play acknowledgement is temporarily unavailable"
                        )
                    raise PurchaseVerificationUnavailableError(
                        "Google Play acknowledgement service is unavailable"
                    )
        except (PurchaseVerificationRejectedError, PurchaseVerificationUnavailableError):
            raise
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            raise PurchaseVerificationUnavailableError(
                "Google Play acknowledgement could not be completed"
            ) from exc




class GooglePlayServiceAccountTokenProvider:
    """Optional OAuth token provider backed by a Google service-account JSON object."""

    def __init__(self, credentials: Any) -> None:
        self._credentials = credentials
        self._lock = asyncio.Lock()

    @classmethod
    def from_service_account_info(cls, info: dict[str, Any]) -> GooglePlayServiceAccountTokenProvider:
        try:
            from google.oauth2 import service_account
        except ImportError as exc:
            raise RuntimeError(
                "Install the google-play optional dependency to use service-account credentials"
            ) from exc
        credentials = service_account.Credentials.from_service_account_info(
            info,
            scopes=[GooglePlayPurchaseVerifier._SCOPE],
        )
        return cls(credentials)

    async def __call__(self) -> str:
        async with self._lock:
            if not self._credentials.valid or self._credentials.expired:
                try:
                    from google.auth.transport.requests import Request
                except ImportError as exc:
                    raise RuntimeError("Google authentication transport is not installed") from exc
                await asyncio.to_thread(self._credentials.refresh, Request())
            token = self._credentials.token
            if not isinstance(token, str) or not token:
                raise RuntimeError("Google OAuth did not return an access token")
            return token
