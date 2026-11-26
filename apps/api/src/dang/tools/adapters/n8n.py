from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict


class N8nResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    result: dict[str, Any] | None = None
    execution_id: str | None = None
    error_code: str | None = None
    message: str | None = None


class N8nAdapter:
    def __init__(self, *, webhook_url: str, shared_secret: str, timeout_seconds: int = 30) -> None:
        if not webhook_url.startswith("https://"):
            raise ValueError("The n8n webhook URL must use HTTPS")
        if len(shared_secret) < 32:
            raise ValueError("The webhook signing secret must contain at least 32 characters")
        self._url = webhook_url
        self._secret = shared_secret.encode("utf-8")
        self._timeout = httpx.Timeout(timeout_seconds, connect=min(timeout_seconds, 5))

    def _signature(self, body: bytes, timestamp: str) -> str:
        message = timestamp.encode("ascii") + b"." + body
        return hmac.new(self._secret, message, hashlib.sha256).hexdigest()

    async def execute(self, payload: dict[str, Any]) -> N8nResult:
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        timestamp = str(int(time.time()))
        headers = {
            "Content-Type": "application/json",
            "X-DANG-Timestamp": timestamp,
            "X-DANG-Signature": self._signature(body, timestamp),
        }
        async with httpx.AsyncClient(timeout=self._timeout, follow_redirects=False) as client:
            response = await client.post(self._url, content=body, headers=headers)
            response.raise_for_status()
        return N8nResult.model_validate(response.json())
