from __future__ import annotations

import ipaddress
import json
import re
from typing import Any
from urllib.parse import urlsplit

import httpx

from dang.tools.contracts import ExecutorResult


class N8nResult(ExecutorResult):
    """Backward-compatible n8n response name using the shared result contract."""


class N8nAdapter:
    """Optional legacy adapter for operator-configured n8n webhooks.

    It is deliberately not part of the required integration path. Egress policy
    must still constrain the configured destination at the runtime/network layer.
    """

    def __init__(
        self,
        *,
        webhook_url: str,
        shared_secret: str,
        timeout_seconds: int = 30,
        transport: httpx.AsyncBaseTransport | None = None,
        proxy_url: str | None = None,
        max_request_bytes: int = 1_048_576,
        max_response_bytes: int = 1_048_576,
    ) -> None:
        if not isinstance(webhook_url, str):
            raise TypeError("The n8n webhook URL must be a string")
        parsed = urlsplit(webhook_url)
        hostname = (parsed.hostname or "").lower().rstrip(".")
        try:
            ipaddress.ip_address(hostname)
        except ValueError:
            pass
        else:
            raise ValueError("The n8n webhook URL must use a DNS hostname")
        if (
            parsed.scheme != "https"
            or not hostname
            or parsed.port not in {None, 443}
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or not parsed.path.startswith("/")
            or "\\" in parsed.path
            or any(part in {".", ".."} for part in parsed.path.split("/"))
            or re.search(r"%(?:2e|2f|5c)", parsed.path, flags=re.IGNORECASE)
        ):
            raise ValueError("The n8n webhook URL must be a fixed HTTPS endpoint")
        if (
            not isinstance(shared_secret, str)
            or len(shared_secret) < 32
            or len(shared_secret) > 4096
            or "\r" in shared_secret
            or "\n" in shared_secret
        ):
            raise ValueError(
                "The gateway secret must contain at least 32 characters "
                "and at most 4096 safe characters"
            )
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, int)
            or not 1 <= timeout_seconds <= 300
        ):
            raise ValueError("The n8n timeout must be between 1 and 300 seconds")
        for value, label in (
            (max_request_bytes, "request"),
            (max_response_bytes, "response"),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not 1 <= value <= 4_194_304
            ):
                raise ValueError(f"The n8n {label} limit must be between 1 byte and 4 MiB")
        self._url = webhook_url
        self._gateway_key = shared_secret
        self._timeout = httpx.Timeout(
            timeout_seconds, connect=min(timeout_seconds, 5)
        )
        self._transport = transport
        self._proxy_url = proxy_url
        self._max_request_bytes = max_request_bytes
        self._max_response_bytes = max_response_bytes

    def _headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "X-DANG-Gateway-Key": self._gateway_key,
        }

    async def execute(self, payload: dict[str, Any]) -> N8nResult:
        outbound_payload = payload
        if payload.get("contract_version") == "1.2":
            outbound_payload = dict(payload)
            tool_payload = dict(payload.get("tool") or {})
            tool_payload.pop("execution_target_ref", None)
            outbound_payload["tool"] = tool_payload
            outbound_payload["contract_version"] = (
                "1.0" if "organization_id" in payload else "1.1"
            )
        try:
            body = json.dumps(
                outbound_payload,
                separators=(",", ":"),
                sort_keys=True,
                allow_nan=False,
            ).encode("utf-8")
        except (TypeError, ValueError):
            return N8nResult(status="failed", error_code="N8N_PAYLOAD_INVALID")
        if len(body) > self._max_request_bytes:
            return N8nResult(status="failed", error_code="N8N_REQUEST_TOO_LARGE")

        try:
            async with httpx.AsyncClient(
                timeout=self._timeout,
                follow_redirects=False,
                trust_env=False,
                transport=self._transport,
                proxy=self._proxy_url,
            ) as client, client.stream(
                "POST",
                self._url,
                content=body,
                headers=self._headers(),
                ) as response:
                if response.status_code < 200 or response.status_code >= 300:
                    return N8nResult(
                        status="accepted",
                        message=(
                            "n8n response was not definitive; reconcile before retry"
                        ),
                    )
                content_length = response.headers.get("content-length")
                if content_length is not None:
                    try:
                        if int(content_length) > self._max_response_bytes:
                            return N8nResult(
                                status="accepted",
                                message="n8n response exceeded the configured limit",
                            )
                    except ValueError:
                        return N8nResult(
                            status="accepted",
                            message="n8n response length was invalid",
                        )
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > self._max_response_bytes:
                        return N8nResult(
                            status="accepted",
                            message="n8n response exceeded the configured limit",
                        )
                    chunks.append(chunk)
            try:
                decoded = json.loads(b"".join(chunks))
                json.dumps(decoded, allow_nan=False)
                return N8nResult.model_validate(decoded)
            except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
                return N8nResult(
                    status="accepted",
                    message="n8n returned an invalid result; reconciliation is required",
                )
        except Exception:  # noqa: BLE001
            # A webhook may have caused a side effect before its response was lost.
            return N8nResult(
                status="accepted",
                message="n8n execution outcome is unknown; reconciliation is required",
            )
