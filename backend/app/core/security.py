import hashlib
import hmac
import time

from fastapi import Header, HTTPException, Request, status

from app.core.config import get_settings


async def require_internal_api_key(
    x_dang_api_key: str | None = Header(default=None, alias="X-DANG-API-Key"),
) -> None:
    expected = get_settings().dang_internal_api_key
    if not expected or not x_dang_api_key or not hmac.compare_digest(x_dang_api_key, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="unauthorized")


def verify_webhook_signature(
    *, timestamp: str | None, signature: str | None, body: bytes
) -> bool:
    settings = get_settings()
    secret = settings.webhook_signing_secret
    if not secret or not timestamp or not signature:
        return False
    if not signature.startswith("sha256="):
        return False
    supplied = signature.removeprefix("sha256=")
    if len(supplied) != hashlib.sha256().digest_size * 2:
        return False
    try:
        int(supplied, 16)
        sent_at = int(timestamp)
    except ValueError:
        return False
    if abs(int(time.time()) - sent_at) > settings.webhook_allowed_clock_skew_seconds:
        return False
    signed = timestamp.encode() + b"." + body
    digest = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return hmac.compare_digest(digest, supplied)


async def require_signed_webhook(request: Request) -> bytes:
    max_bytes = get_settings().webhook_max_body_bytes
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > max_bytes:
                raise HTTPException(status_code=413, detail="webhook_body_too_large")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="invalid_content_length") from exc

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail="webhook_body_too_large")
        chunks.append(chunk)
    body = b"".join(chunks)
    if not verify_webhook_signature(
        timestamp=request.headers.get("X-DANG-Timestamp"),
        signature=request.headers.get("X-DANG-Signature"),
        body=body,
    ):
        raise HTTPException(status_code=401, detail="invalid_webhook_signature")
    return body
