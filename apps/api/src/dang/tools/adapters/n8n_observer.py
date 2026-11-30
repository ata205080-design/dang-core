from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
from typing import Any, Callable, ClassVar
from urllib.parse import quote, urlsplit

import httpx

from dang.tools.recovery import ExternalExecutionState


class N8nExecutionObserver:
    """Read-only observer for n8n execution metadata and persisted node output."""

    _SUPPORTED_STATUSES: ClassVar[frozenset[str]] = frozenset(
        {
            "new",
            "running",
            "waiting",
            "success",
            "error",
            "crashed",
            "canceled",
            "unknown",
        }
    )

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        timeout_seconds: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
        proxy_url: str | None = None,
        max_response_bytes: int = 2_097_152,
        resolver: Callable[..., Any] = socket.getaddrinfo,
    ) -> None:
        if not isinstance(base_url, str):
            raise ValueError("n8n API base URL must be a string")
        normalized_url = base_url.rstrip("/")
        parsed = urlsplit(normalized_url)
        hostname = (parsed.hostname or "").lower().rstrip(".")
        try:
            ipaddress.ip_address(hostname)
        except ValueError:
            pass
        else:
            raise ValueError("n8n API base URL must use a DNS hostname")
        if (
            parsed.scheme != "https"
            or not hostname
            or parsed.port not in {None, 443}
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or (parsed.path and not parsed.path.startswith("/"))
            or "\\" in parsed.path
            or any(part in {".", ".."} for part in parsed.path.split("/"))
            or re.search(r"%(?:2e|2f|5c)", parsed.path, flags=re.IGNORECASE)
        ):
            raise ValueError("n8n API base URL must be a fixed HTTPS endpoint")
        if (
            not isinstance(api_key, str)
            or len(api_key.strip()) < 16
            or len(api_key) > 4096
            or "\r" in api_key
            or "\n" in api_key
        ):
            raise ValueError("n8n API key is invalid")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 1 <= timeout_seconds <= 60
        ):
            raise ValueError("Timeout must be between 1 and 60 seconds")
        if (
            isinstance(max_response_bytes, bool)
            or not isinstance(max_response_bytes, int)
            or not 1 <= max_response_bytes <= 8_388_608
        ):
            raise ValueError("n8n response limit must be between 1 byte and 8 MiB")
        self._base_url = normalized_url
        self._api_key = api_key
        self._timeout = httpx.Timeout(
            timeout_seconds,
            connect=min(timeout_seconds, 5.0),
        )
        self._transport = transport
        self._proxy_url = proxy_url
        self._max_response_bytes = max_response_bytes
        self._resolver = resolver

    async def _validate_public_dns(self, hostname: str) -> None:
        records = await asyncio.to_thread(
            self._resolver, hostname, 443, 0, socket.SOCK_STREAM
        )
        addresses = {record[4][0] for record in records}
        if not addresses:
            raise ValueError("n8n API hostname did not resolve")
        for address in addresses:
            if not ipaddress.ip_address(address).is_global:
                raise ValueError("n8n API hostname resolved to a non-public IP address")

    async def get_execution_state(
        self, *, workflow_id: str, execution_id: str
    ) -> ExternalExecutionState:
        if (
            not isinstance(workflow_id, str)
            or not isinstance(execution_id, str)
            or not workflow_id.strip()
            or not execution_id.strip()
            or len(workflow_id) > 256
            or len(execution_id) > 256
            or any(ord(char) < 33 or ord(char) > 126 for char in workflow_id + execution_id)
        ):
            raise ValueError("Workflow ID and execution ID must be valid bounded strings")

        await self._validate_public_dns(urlsplit(self._base_url).hostname or "")
        encoded_execution_id = quote(execution_id, safe="")
        url = f"{self._base_url}/api/v1/executions/{encoded_execution_id}"
        headers = {"X-N8N-API-KEY": self._api_key, "Accept": "application/json"}

        content = bytearray()
        async with (
            httpx.AsyncClient(
                timeout=self._timeout,
                transport=self._transport,
                proxy=self._proxy_url,
                follow_redirects=False,
                trust_env=False,
            ) as client,
            client.stream(
                "GET",
                url,
                params={"includeData": "true"},
                headers=headers,
            ) as response,
        ):
            response.raise_for_status()
            content_length = response.headers.get("content-length")
            if content_length is not None:
                try:
                    declared_length = int(content_length)
                except ValueError as exc:
                    raise ValueError(
                        "n8n execution response has invalid Content-Length"
                    ) from exc
                if declared_length > self._max_response_bytes:
                    raise ValueError("n8n execution response exceeds configured limit")
            async for chunk in response.aiter_bytes():
                content.extend(chunk)
                if len(content) > self._max_response_bytes:
                    raise ValueError("n8n execution response exceeds configured limit")

        payload: Any = json.loads(content)
        if not isinstance(payload, dict):
            raise TypeError("n8n execution response must be an object")

        returned_execution_id = payload.get("id")
        if (
            not isinstance(returned_execution_id, str)
            or returned_execution_id != execution_id
        ):
            raise ValueError("n8n returned a different execution")

        returned_workflow_id = payload.get("workflowId")
        if returned_workflow_id != workflow_id:
            raise ValueError("n8n execution belongs to a different workflow")

        status = payload.get("status")
        if not isinstance(status, str) or status not in self._SUPPORTED_STATUSES:
            status = "unknown"

        execution_data = payload.get("data")
        result_data = (
            execution_data.get("resultData")
            if isinstance(execution_data, dict)
            else None
        )
        run_data = (
            result_data.get("runData")
            if isinstance(result_data, dict)
            else None
        )
        result_available = isinstance(run_data, dict) and bool(run_data)
        evidence_reference = (
            f"n8n://{workflow_id}/executions/{execution_id}"
            if status == "success" and result_available
            else None
        )

        return ExternalExecutionState(
            status=status,
            result_available=result_available,
            evidence_reference=evidence_reference,
        )
