from __future__ import annotations

import inspect
import json
import logging
import os
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response, status

from dang.billing.google_play_rtdn import (
    GooglePlayRtdnReceiver,
    RtdnAuthenticationError,
    RtdnPayloadError,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/billing/google-play", tags=["billing"])
MAX_PUBSUB_BODY_BYTES = 128 * 1024

RtdnProcessor = Callable[[Any], Awaitable[None]]


def get_rtdn_receiver(request: Request) -> GooglePlayRtdnReceiver:
    configured = getattr(request.app.state, "google_play_rtdn_receiver", None)
    if isinstance(configured, GooglePlayRtdnReceiver):
        return configured

    audience = os.getenv("GOOGLE_PLAY_RTDN_AUDIENCE", "").strip()
    service_account = os.getenv("GOOGLE_PLAY_RTDN_SERVICE_ACCOUNT_EMAIL", "").strip()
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

    raw_body = await request.body()
    if not raw_body or len(raw_body) > MAX_PUBSUB_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Pub/Sub message is empty or too large")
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

    processor = getattr(request.app.state, "google_play_rtdn_processor", None)
    if processor is None or not callable(processor):
        # A non-2xx response makes Pub/Sub retry; do not silently drop a valid event.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Play RTDN processor is not configured",
        )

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
