from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


class RtdnAuthenticationError(ValueError):
    """The Pub/Sub push request is not authenticated for this endpoint."""


class RtdnPayloadError(ValueError):
    """The Pub/Sub message is malformed or is not a subscription notification."""


@dataclass(frozen=True, slots=True)
class GooglePlayRtdnNotification:
    message_id: str
    package_name: str
    purchase_token: str
    subscription_id: str
    notification_type: int
    publish_time: str | None


TokenVerifier = Callable[[str, str, str], dict[str, Any]]


def parse_rtdn_publish_time(value: str | None) -> datetime:
    """Parse Pub/Sub publishTime as an aware timestamp; reject missing/ambiguous clocks."""
    if not isinstance(value, str) or not value.strip():
        raise RtdnPayloadError("Pub/Sub publish time is required for ordered subscription updates")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise RtdnPayloadError("Pub/Sub publish time is invalid") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise RtdnPayloadError("Pub/Sub publish time must include a timezone")
    return parsed.astimezone(timezone.utc)


class GooglePlayRtdnReceiver:
    """Authenticate Pub/Sub OIDC push and decode Google Play RTDN envelopes.

    This component only authenticates and parses notifications. Callers must
    re-fetch the current subscription state from Google Play before changing
    entitlements; RTDN payloads are not authoritative purchase state.
    """

    def __init__(
        self,
        *,
        audience: str,
        expected_service_account_email: str,
        token_verifier: TokenVerifier | None = None,
    ) -> None:
        if not audience.strip() or not expected_service_account_email.strip():
            raise ValueError("RTDN audience and service-account email are required")
        self._audience = audience
        self._expected_email = expected_service_account_email.lower()
        self._token_verifier = token_verifier or self._verify_google_token

    @staticmethod
    def _verify_google_token(token: str, audience: str, expected_email: str) -> dict[str, Any]:
        try:
            from google.auth.transport.requests import Request
            from google.oauth2 import id_token
        except ImportError as exc:
            raise RtdnAuthenticationError("Google authentication dependencies are unavailable") from exc
        try:
            claims = id_token.verify_oauth2_token(token, Request(), audience=audience)
        except Exception as exc:
            raise RtdnAuthenticationError("Pub/Sub OIDC token verification failed") from exc
        return claims

    def authenticate(self, authorization: str | None) -> None:
        if not authorization or not authorization.startswith("Bearer "):
            raise RtdnAuthenticationError("Bearer OIDC token is required")
        token = authorization[7:].strip()
        if not token or any(char.isspace() for char in token):
            raise RtdnAuthenticationError("Malformed OIDC bearer token")
        claims = self._token_verifier(token, self._audience, self._expected_email)
        if claims.get("iss") not in {"accounts.google.com", "https://accounts.google.com"}:
            raise RtdnAuthenticationError("Unexpected OIDC issuer")
        if claims.get("email_verified") is not True:
            raise RtdnAuthenticationError("Pub/Sub service-account email is not verified")
        email = claims.get("email")
        if not isinstance(email, str) or email.lower() != self._expected_email:
            raise RtdnAuthenticationError("Unexpected Pub/Sub service account")
        if claims.get("aud") != self._audience:
            raise RtdnAuthenticationError("Unexpected OIDC audience")

    @staticmethod
    def decode(payload: dict[str, Any]) -> GooglePlayRtdnNotification:
        if not isinstance(payload, dict):
            raise RtdnPayloadError("Pub/Sub envelope must be an object")
        message = payload.get("message")
        if not isinstance(message, dict):
            raise RtdnPayloadError("Pub/Sub message is missing")
        message_id = message.get("messageId")
        encoded = message.get("data")
        if not isinstance(message_id, str) or not message_id or len(message_id) > 256:
            raise RtdnPayloadError("Pub/Sub message ID is invalid")
        if not isinstance(encoded, str) or not encoded or len(encoded) > 131072:
            raise RtdnPayloadError("Pub/Sub message data is invalid")
        try:
            raw = base64.b64decode(encoded, validate=True)
            data = json.loads(raw)
        except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RtdnPayloadError("Pub/Sub message data is not valid base64 JSON") from exc
        if not isinstance(data, dict):
            raise RtdnPayloadError("Google Play notification must be an object")
        notification = data.get("subscriptionNotification")
        package_name = data.get("packageName")
        if not isinstance(notification, dict):
            raise RtdnPayloadError("Only subscription notifications are supported")
        purchase_token = notification.get("purchaseToken")
        subscription_id = notification.get("subscriptionId")
        notification_type = notification.get("notificationType")
        if not isinstance(package_name, str) or not package_name or len(package_name) > 255:
            raise RtdnPayloadError("Google Play package name is invalid")
        if (
            not isinstance(purchase_token, str)
            or not purchase_token
            or len(purchase_token) > 4096
            or any(char.isspace() for char in purchase_token)
        ):
            raise RtdnPayloadError("Google Play purchase token is invalid")
        if not isinstance(subscription_id, str) or not subscription_id or len(subscription_id) > 200:
            raise RtdnPayloadError("Google Play subscription ID is invalid")
        if isinstance(notification_type, bool) or not isinstance(notification_type, int) or notification_type < 0:
            raise RtdnPayloadError("Google Play notification type is invalid")
        publish_time = message.get("publishTime")
        parse_rtdn_publish_time(publish_time)
        return GooglePlayRtdnNotification(
            message_id=message_id,
            package_name=package_name,
            purchase_token=purchase_token,
            subscription_id=subscription_id,
            notification_type=notification_type,
            publish_time=publish_time,
        )
