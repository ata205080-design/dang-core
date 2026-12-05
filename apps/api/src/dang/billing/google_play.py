from __future__ import annotations

import asyncio
import hashlib
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, ClassVar
from urllib.parse import quote
from uuid import UUID

import httpx

from dang.billing.contracts import GooglePlayLineItem, SubscriptionStatus, VerifiedProviderEvent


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



def _validated_play_token(value: Any, *, field_name: str) -> str | None:
    if value is None:
        return None
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 4096
        or any(char.isspace() for char in value)
    ):
        raise PurchaseVerificationRejectedError(f"Google Play returned invalid {field_name}")
    return value


def _obfuscated_account_id(container: Any, *, field_name: str) -> str | None:
    if container is None:
        return None
    if not isinstance(container, dict):
        raise PurchaseVerificationRejectedError(f"Google Play returned invalid {field_name}")
    value = container.get("obfuscatedExternalAccountId")
    if value is None:
        return None
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise PurchaseVerificationRejectedError(f"Google Play returned invalid {field_name}")
    return value


def _parse_google_play_line_items(payload: Any) -> tuple[GooglePlayLineItem, ...]:
    if not isinstance(payload, list) or not 1 <= len(payload) <= 20:
        raise PurchaseVerificationRejectedError("Google Play returned an invalid subscription line-item set")
    normalized: list[GooglePlayLineItem] = []
    for item in payload:
        if not isinstance(item, dict):
            raise PurchaseVerificationRejectedError("Google Play returned an invalid subscription line item")
        product_id = item.get("productId")
        if not isinstance(product_id, str) or not product_id or len(product_id) > 200:
            raise PurchaseVerificationRejectedError("Google Play returned an invalid line-item product ID")

        expiry_time = None
        raw_expiry = item.get("expiryTime")
        if raw_expiry is not None:
            try:
                expiry_time = datetime.fromisoformat(str(raw_expiry))
            except (TypeError, ValueError) as exc:
                raise PurchaseVerificationRejectedError("Google Play returned an invalid line-item expiry") from exc
            if expiry_time.tzinfo is None or expiry_time.utcoffset() is None:
                raise PurchaseVerificationRejectedError("Google Play line-item expiry must include a timezone")

        deferred = item.get("deferredItemReplacement")
        deferred_product = None
        if deferred is not None:
            if not isinstance(deferred, dict):
                raise PurchaseVerificationRejectedError("Google Play returned invalid deferred replacement metadata")
            deferred_product = deferred.get("productId")
            if not isinstance(deferred_product, str) or not deferred_product or len(deferred_product) > 200:
                raise PurchaseVerificationRejectedError("Google Play returned invalid deferred replacement product")

        replacement = item.get("itemReplacement")
        replacement_product = None
        replacement_mode = None
        if replacement is not None:
            if not isinstance(replacement, dict):
                raise PurchaseVerificationRejectedError("Google Play returned invalid item replacement metadata")
            replacement_product = replacement.get("productId")
            if not isinstance(replacement_product, str) or not replacement_product or len(replacement_product) > 200:
                raise PurchaseVerificationRejectedError("Google Play returned invalid replaced product")
            replacement_mode = replacement.get("replacementMode")
            if replacement_mode is not None and (
                not isinstance(replacement_mode, str) or len(replacement_mode) > 64
            ):
                raise PurchaseVerificationRejectedError("Google Play returned invalid replacement mode")

        normalized.append(
            GooglePlayLineItem(
                product_id=product_id,
                expiry_time=expiry_time.astimezone(UTC) if expiry_time is not None else None,
                deferred_replacement_product_id=deferred_product,
                replacement_product_id=replacement_product,
                replacement_mode=replacement_mode,
            )
        )
    return tuple(normalized)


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
        organization_id: UUID | None,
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
        obfuscated_account_id = _obfuscated_account_id(
            account_identifiers, field_name="external account identifier"
        )
        out_of_app = payload.get("outOfAppPurchaseContext")
        if out_of_app is not None and not isinstance(out_of_app, dict):
            raise PurchaseVerificationRejectedError("Google Play returned invalid out-of-app purchase context")
        expired_purchase_token = _validated_play_token(
            out_of_app.get("expiredPurchaseToken") if isinstance(out_of_app, dict) else None,
            field_name="expired purchase token",
        )
        expired_account_id = _obfuscated_account_id(
            out_of_app.get("expiredExternalAccountIdentifiers") if isinstance(out_of_app, dict) else None,
            field_name="expired external account identifier",
        )
        linked_purchase_token = _validated_play_token(
            payload.get("linkedPurchaseToken"), field_name="linked purchase token"
        )
        if linked_purchase_token == purchase_token or expired_purchase_token == purchase_token:
            raise PurchaseVerificationRejectedError("Google Play returned a self-linked purchase token")

        if organization_id is not None:
            if obfuscated_account_id != google_play_obfuscated_account_id(organization_id):
                raise PurchaseVerificationRejectedError(
                    "Google Play purchase is not bound to this organization"
                )
        elif obfuscated_account_id is None and expired_account_id is None:
            raise PurchaseVerificationRejectedError(
                "Google Play purchase has no verifiable organization account identifier"
            )

        normalized_line_items = _parse_google_play_line_items(payload.get("lineItems"))
        matching = [item for item in normalized_line_items if item.product_id == product_id]
        if len(matching) != 1 or matching[0].expiry_time is None:
            raise PurchaseVerificationRejectedError(
                "Requested Google Play product has no unambiguous active expiry"
            )
        expiry = matching[0].expiry_time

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
            product_id=matching[0].product_id,
            linked_purchase_token=linked_purchase_token,
            expired_purchase_token=expired_purchase_token,
            obfuscated_external_account_id=obfuscated_account_id,
            expired_obfuscated_external_account_id=expired_account_id,
            line_items=normalized_line_items,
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
