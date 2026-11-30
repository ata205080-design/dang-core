import hashlib
import hmac
import time

from app.core.config import get_settings
from app.core.security import verify_webhook_signature


def _signature(timestamp: str, body: bytes) -> str:
    return hmac.new(
        b"test-secret", timestamp.encode() + b"." + body, hashlib.sha256
    ).hexdigest()


def test_webhook_signature_accepts_valid_payload(monkeypatch):
    monkeypatch.setenv("WEBHOOK_SIGNING_SECRET", "test-secret")
    get_settings.cache_clear()
    timestamp = str(int(time.time()))
    body = b'{"event":"inventory.updated"}'

    assert verify_webhook_signature(
        timestamp=timestamp, signature=f"sha256={_signature(timestamp, body)}", body=body
    )
    get_settings.cache_clear()


def test_webhook_signature_rejects_modified_body(monkeypatch):
    monkeypatch.setenv("WEBHOOK_SIGNING_SECRET", "test-secret")
    get_settings.cache_clear()
    timestamp = str(int(time.time()))
    body = b'{"event":"inventory.updated"}'

    assert not verify_webhook_signature(
        timestamp=timestamp,
        signature=f"sha256={_signature(timestamp, body)}",
        body=b'{"event":"inventory.deleted"}',
    )
    get_settings.cache_clear()


def test_webhook_signature_rejects_stale_timestamp(monkeypatch):
    monkeypatch.setenv("WEBHOOK_SIGNING_SECRET", "test-secret")
    monkeypatch.setenv("WEBHOOK_ALLOWED_CLOCK_SKEW_SECONDS", "30")
    get_settings.cache_clear()
    timestamp = str(int(time.time()) - 300)
    body = b'{"event":"inventory.updated"}'

    assert not verify_webhook_signature(
        timestamp=timestamp, signature=f"sha256={_signature(timestamp, body)}", body=body
    )
    get_settings.cache_clear()


def test_webhook_signature_requires_sha256_prefix(monkeypatch):
    monkeypatch.setenv("WEBHOOK_SIGNING_SECRET", "test-secret")
    get_settings.cache_clear()
    timestamp = str(int(time.time()))
    body = b'{"event":"inventory.updated"}'

    assert not verify_webhook_signature(
        timestamp=timestamp, signature=_signature(timestamp, body), body=body
    )
    get_settings.cache_clear()


def test_webhook_signature_rejects_non_hex_digest(monkeypatch):
    monkeypatch.setenv("WEBHOOK_SIGNING_SECRET", "test-secret")
    get_settings.cache_clear()
    timestamp = str(int(time.time()))

    assert not verify_webhook_signature(
        timestamp=timestamp, signature="sha256=" + ("z" * 64), body=b"{}"
    )
    get_settings.cache_clear()
