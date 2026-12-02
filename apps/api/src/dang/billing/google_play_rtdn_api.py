from __future__ import annotations

import inspect
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response, status

from dang.billing.google_play import (
    GooglePlayPurchaseVerifier,
    GooglePlayServiceAccountTokenProvider,
)
from dang.billing.google_play_rtdn import (
    GooglePlayRtdnReceiver,
    RtdnAuthenticationError,
    RtdnPayloadError,
)
from dang.billing.google_play_rtdn_processor import GooglePlayRtdnProcessor

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/google-play", tags=["billing"])
MAX_PUBSUB_BODY_BYTES = 128 * 1024

RtdnProcessor = Callable[[Any], Awaitable[None]]


def get_rtdn_receiver(request: Request) -> GooglePlayRtdnReceiver:
    configured = getattr(request.app.state, "google_play_rtdn_receiver", None)
    if isinstance(configured, GooglePlayRtdnReceiver):
        return configured

    settings = getattr(request.app.state, "settings", None)
    if settings is None:
        from dang.core.config import get_settings

        settings = get_settings()
    audience = settings.google_play_rtdn_audience.strip()
    service_account = settings.google_play_rtdn_service_account_email.strip()
    if not audience or not service_account:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Play RTDN authentication is not configured",
        )
    try:
        configured = GooglePlayRtdnReceiver(
            audience=audience,
            expected_service_account_email=service_account,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Play RTDN authentication is not configured",
        ) from exc
    request.app.state.google_play_rtdn_receiver = configured
    return configured


def get_rtdn_processor(request: Request) -> GooglePlayRtdnProcessor:
    configured = getattr(request.app.state, "google_play_rtdn_processor", None)
    if callable(configured):
        return configured
    settings = getattr(request.app.state, "settings", None)
    if settings is None:
        from dang.core.config import get_settings

        settings = get_settings()
    package_name = settings.google_play_package_name.strip()
    service_account_json = settings.google_play_service_account_json.get_secret_value()
    client = getattr(request.app.state, "supabase_rest", None)
    if not package_name or not service_account_json or client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Play RTDN processor is not configured",
        )
    try:
        service_account_info = json.loads(service_account_json)
        if not isinstance(service_account_info, dict):
            raise TypeError("Google service-account configuration must be an object")
        token_provider = GooglePlayServiceAccountTokenProvider.from_service_account_info(
            service_account_info
        )
        verifier = GooglePlayPurchaseVerifier(
            package_name=package_name,
            access_token_provider=token_provider,
        )
        configured = GooglePlayRtdnProcessor(
            package_name=package_name,
            verifier=verifier,
            client=client,
        )
    except (ValueError, RuntimeError, ImportError) as exc:
        logger.exception("Google Play RTDN processor configuration failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Play RTDN processor is not configured",
        ) from exc
    request.app.state.google_play_rtdn_processor = configured
    return configured


@router.post("/notifications", status_code=status.HTTP_202_ACCEPTED)
async def receive_google_play_rtdn(request: Request) -> Response:
    """Authenticate and hand off a Pub/Sub push; never acknowledge an unprocessed event."""
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared_size = int(content_length)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid request size") from exc
        if declared_size < 1 or declared_size > MAX_PUBSUB_BODY_BYTES:
            raise HTTPException(status_code=413, detail="Pub/Sub message is too large")

    raw_body = bytearray()
    async for chunk in request.stream():
        if len(raw_body) + len(chunk) > MAX_PUBSUB_BODY_BYTES:
            raise HTTPException(status_code=413, detail="Pub/Sub message is too large")
        raw_body.extend(chunk)
    if not raw_body:
        raise HTTPException(status_code=400, detail="Pub/Sub message is empty")
    try:
        payload = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid Pub/Sub JSON envelope") from exc

    receiver = get_rtdn_receiver(request)
    try:
        receiver.authenticate(request.headers.get("authorization"))
        notification = receiver.decode(payload)
    except RtdnAuthenticationError as exc:
        raise HTTPException(status_code=401, detail="Invalid Pub/Sub OIDC identity") from exc
    except RtdnPayloadError as exc:
        raise HTTPException(status_code=400, detail="Invalid Google Play notification") from exc

    processor = get_rtdn_processor(request)

    try:
        result = processor(notification)
        if inspect.isawaitable(result):
            await result
    except Exception as exc:
        logger.exception(
            "Google Play RTDN processing failed for Pub/Sub message %s",
            notification.message_id,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Play notification processing is temporarily unavailable",
        ) from exc

    return Response(status_code=status.HTTP_204_NO_CONTENT)
