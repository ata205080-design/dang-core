"""Optional n8n integration package; not required by the DANG core."""

from __future__ import annotations

from .adapter import N8nAdapter, N8nResult


def build_adapter(
    *,
    webhook_url: str,
    shared_secret: str,
    proxy_url: str | None = None,
) -> N8nAdapter:
    """Build the optional n8n tool adapter."""
    return N8nAdapter(
        webhook_url=webhook_url,
        shared_secret=shared_secret,
        proxy_url=proxy_url,
    )


__all__ = ["N8nAdapter", "N8nResult", "build_adapter"]
