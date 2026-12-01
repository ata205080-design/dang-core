"""Optional n8n integration entry point.

The DANG core imports this module only when the n8n integration is configured.
"""
from __future__ import annotations

from typing import Any


def build_adapter(
    *,
    webhook_url: str,
    shared_secret: str,
    proxy_url: str | None = None,
) -> Any:
    """Build the optional n8n tool adapter without a core-level dependency."""
    from dang.tools.adapters.n8n import N8nAdapter

    return N8nAdapter(
        webhook_url=webhook_url,
        shared_secret=shared_secret,
        proxy_url=proxy_url,
    )
