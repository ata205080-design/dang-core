from __future__ import annotations

import os
from urllib.parse import urlsplit


def require_egress_policy_acknowledgement(
    *, enforced: bool | None = None, proxy_url: str | None = None
) -> str:
    """Return the explicitly configured egress proxy after requiring operator attestation.

    This startup gate routes remote tool traffic through the proxy, but does not
    prove that the proxy itself enforces the required destination/IP policy.
    """
    is_enforced = (
        os.getenv("DANG_EGRESS_POLICY_ENFORCED", "false").strip().lower() == "true"
        if enforced is None
        else enforced
    )
    if not is_enforced:
        raise RuntimeError(
            "Remote tool integrations require DANG_EGRESS_POLICY_ENFORCED=true "
            "after connection-time egress controls are deployed and verified"
        )

    configured_proxy_url = (
        os.getenv("DANG_EGRESS_PROXY_URL", "").strip()
        if proxy_url is None
        else proxy_url.strip()
    )
    if not configured_proxy_url:
        raise RuntimeError(
            "Remote tool integrations require DANG_EGRESS_PROXY_URL to route "
            "outbound requests through the controlled egress proxy"
        )
    try:
        parsed = urlsplit(configured_proxy_url)
        port = parsed.port
    except ValueError as exc:
        raise RuntimeError("DANG_EGRESS_PROXY_URL is invalid") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or port is None
        or not 1 <= port <= 65535
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise RuntimeError(
            "DANG_EGRESS_PROXY_URL must be an HTTP(S) proxy URL with an explicit port "
            "and no credentials, path, query, or fragment"
        )
    return configured_proxy_url
