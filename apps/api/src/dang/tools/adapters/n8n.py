from __future__ import annotations

import json
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from dang.tools.contracts import ExternalExecutionUncertain


class N8nResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["accepted", "succeeded", "failed"]
    result: dict[str, Any] | None = None
    execution_id: str | None = None
    error_code: str | None = None
    message: str | None = None

    @model_validator(mode="after")
    def validate_execution_outcome(self) -> N8nResult:
        if self.status == "succeeded":
            if self.result is None:
                raise ValueError("A succeeded n8n response must include a result object")
            if self.error_code is not None:
                raise ValueError("A succeeded n8n response cannot include an error code")
        elif self.status == "failed":
            if self.result is not None:
                raise ValueError("A failed n8n response cannot include a success result")
            if not self.error_code or not self.error_code.strip():
                raise ValueError("A failed n8n response must include a stable error code")
        elif self.result is not None or self.error_code is not None:
            raise ValueError("An accepted n8n response cannot claim a terminal outcome")
        return self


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
        self._timeout_seconds = timeout_seconds
        self._transport = transport

    def _headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "X-DANG-Gateway-Key": self._gateway_key,
        }

    async def execute(self, payload: dict[str, Any]) -> N8nResult:
        """Compatibility path for callers that do not supply a registry timeout."""
        return await self.execute_with_timeout(
            payload,
            timeout_seconds=self._timeout_seconds,
        )

    async def execute_with_timeout(
        self,
        payload: dict[str, Any],
        *,
        timeout_seconds: int,
    ) -> N8nResult:
        """Execute with the timeout from the trusted, tenant-scoped tool registry."""
        if not 1 <= timeout_seconds <= 300:
            raise ValueError("The n8n timeout must be between 1 and 300 seconds")
        body = json.dumps(
            payload,
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        ).encode("utf-8")
        timeout = httpx.Timeout(
            timeout_seconds,
            connect=min(timeout_seconds, 5),
        )
        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=False,
                transport=self._transport,
            ) as client:
                response = await client.post(
                    self._url, content=body, headers=self._headers()
                )
                response.raise_for_status()
                payload = response.json()
            return N8nResult.model_validate(payload)
        except (httpx.HTTPError, ValueError, TypeError, ValidationError) as exc:
            # Once the POST has been attempted, a transport/HTTP/response-contract
            # failure cannot prove that n8n did not start the workflow.
            raise ExternalExecutionUncertain() from exc
