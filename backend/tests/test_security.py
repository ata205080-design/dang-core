import hashlib
import hmac
import time

from app.core.config import get_settings
from app.core.security import verify_webhook_signature


def test_webhook_signature_accepts_valid_payload(monkeypatch):
    monkeypatch.setenv("WEBHOOK_SIGNING_SECRET", "test-secret")
    get_settings.cache_clear()
    timestamp = str(int(time.time()))
    body = b'{"event":"inventory.updated"}'
    digest = hmac.new(
        b"test-secret", timestamp.encode() + b"." + body, hashlib.sha256
    ).hexdigest()

    assert verify_webhook_signature(
        timestamp=timestamp, signature=f"sha256={digest}", body=body
    )
    get_settings.cache_clear()


def test_webhook_signature_rejects_modified_body(monkeypatch):
    monkeypatch.setenv("WEBHOOK_SIGNING_SECRET", "test-secret")
    get_settings.cache_clear()
    timestamp = str(int(time.time()))
    body = b'{"event":"inventory.updated"}'
    digest = hmac.new(
        b"test-secret", timestamp.encode() + b"." + body, hashlib.sha256
    ).hexdigest()

    assert not verify_webhook_signature(
        timestamp=timestamp,
        signature=f"sha256={digest}",
        body=b'{"event":"inventory.deleted"}',
    )
    get_settings.cache_clear()


def test_webhook_signature_rejects_stale_timestamp(monkeypatch):
    monkeypatch.setenv("WEBHOOK_SIGNING_SECRET", "test-secret")
    monkeypatch.setenv("WEBHOOK_ALLOWED_CLOCK_SKEW_SECONDS", "30")
    get_settings.cache_clear()
    timestamp = str(int(time.time()) - 300)
    body = b'{"event":"inventory.updated"}'
    digest = hmac.new(
        b"test-secret", timestamp.encode() + b"." + body, hashlib.sha256
    ).hexdigest()

    assert not verify_webhook_signature(
        timestamp=timestamp, signature=f"sha256={digest}", body=body
    )
    get_settings.cache_clear()
