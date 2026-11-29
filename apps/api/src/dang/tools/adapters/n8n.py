from __future__ import annotations

import json
from typing import Any, Literal

import httpx
from dang.tools.contracts import ExecutorResult


class N8nResult(ExecutorResult):
    """Backward-compatible n8n response name using the shared result contract."""

class N8nAdapter:
    def __init__(
        self,
        *,
        webhook_url: str,
        shared_secret: str,
        timeout_seconds: int = 30,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not webhook_url.startswith("https://"):
            raise ValueError("The n8n webhook URL must use HTTPS")
        if len(shared_secret) < 32:
            raise ValueError("The gateway secret must contain at least 32 characters")
        if not 1 <= timeout_seconds <= 300:
            raise ValueError("The n8n timeout must be between 1 and 300 seconds")
        self._url = webhook_url
        self._gateway_key = shared_secret
        self._timeout = httpx.Timeout(
            timeout_seconds, connect=min(timeout_seconds, 5)
        )
        self._transport = transport

    def _headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "X-DANG-Gateway-Key": self._gateway_key,
        }

    async def execute(self, payload: dict[str, Any]) -> N8nResult:
        body = json.dumps(
            payload,
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        ).encode("utf-8")
        async with httpx.AsyncClient(
            timeout=self._timeout,
            follow_redirects=False,
            transport=self._transport,
        ) as client:
            response = await client.post(
                self._url, content=body, headers=self._headers()
            )
            response.raise_for_status()
        return N8nResult.model_validate(response.json())
