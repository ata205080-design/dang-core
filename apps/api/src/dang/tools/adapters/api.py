from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from dang.tools.contracts import ExecutorResult


@dataclass(frozen=True, slots=True)
class ApiTarget:
    """Trusted server-side API destination; never constructed from model input."""

    organization_id: UUID
    url: str
    allowed_hostname: str
    auth_header_name: str
    auth_secret: str = field(repr=False)
    timeout_seconds: int = 20
    max_request_bytes: int = 1_048_576
    max_response_bytes: int = 1_048_576

    def __post_init__(self) -> None:
        if (
            not isinstance(self.url, str)
            or not isinstance(self.allowed_hostname, str)
            or not isinstance(self.auth_secret, str)
        ):
            raise ValueError("API target URL, hostname, and secret must be strings")
        parsed = urlsplit(self.url)
        hostname = (parsed.hostname or "").lower().rstrip(".")
        allowed = self.allowed_hostname.lower().rstrip(".")
        try:
            ipaddress.ip_address(hostname)
        except ValueError:
            pass
        else:
            raise ValueError("API target must use an allowlisted DNS hostname, not an IP literal")
        if (
            parsed.scheme != "https"
            or not hostname
            or hostname != allowed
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
            raise ValueError("API target must be a fixed HTTPS URL on its exact allowed host")
        if (
            not isinstance(self.auth_header_name, str)
            or re.fullmatch(
                r"(?:Authorization|X-[A-Za-z0-9-]{1,60})",
                self.auth_header_name,
            )
            is None
        ):
            raise ValueError("API target authentication header name is not allowed")
        if (
            len(self.auth_secret) < 16
            or len(self.auth_secret) > 4096
            or "\r" in self.auth_secret
            or "\n" in self.auth_secret
        ):
            raise ValueError("API target secret is invalid")
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, int)
            or not 1 <= self.timeout_seconds <= 120
        ):
            raise ValueError("API target timeout must be between 1 and 120 seconds")
        if (
            isinstance(self.max_request_bytes, bool)
            or not isinstance(self.max_request_bytes, int)
            or not 1 <= self.max_request_bytes <= 4_194_304
        ):
            raise ValueError("API target request limit must be between 1 byte and 4 MiB")
        if (
            isinstance(self.max_response_bytes, bool)
            or not isinstance(self.max_response_bytes, int)
            or not 1 <= self.max_response_bytes <= 4_194_304
        ):
            raise ValueError("API target response limit must be between 1 byte and 4 MiB")


class ApiFunctionExecutor:
    """Call only preconfigured HTTPS API targets selected by trusted target reference.

    DNS is checked before each request. Production deployments must additionally
    enforce outbound network policy at the runtime/egress layer to prevent DNS
    rebinding between this check and the HTTP client's connection.
    """

    def __init__(
        self,
        targets: Mapping[tuple[UUID, str], ApiTarget],
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        proxy_url: str | None = None,
        resolver: Callable[..., Any] = socket.getaddrinfo,
    ) -> None:
        if not targets:
            raise ValueError("At least one API target must be explicitly configured")
        for target_ref, target in targets.items():
            if (
                not isinstance(target_ref, tuple)
                or len(target_ref) != 2
                or not isinstance(target_ref[0], UUID)
                or not isinstance(target_ref[1], str)
                or re.fullmatch(
                    r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", target_ref[1]
                ) is None
                or not isinstance(target, ApiTarget)
                or target.organization_id != target_ref[0]
            ):
                raise ValueError("API targets must use valid references and ApiTarget values")
        self._targets = dict(targets)
        self._transport = transport
        self._proxy_url = proxy_url
        self._resolver = resolver

    @staticmethod
    def _parse_payload(
        payload: dict[str, Any],
    ) -> tuple[UUID, str, dict[str, Any], str]:
        expected_keys = {
            "contract_version",
            "request_id",
            "trace_id",
            "organization_id",
            "actor",
            "tool",
            "input",
            "execution",
        }
        if not isinstance(payload, dict) or set(payload) != expected_keys:
            raise ValueError("API executor payload does not match the supported contract")
        tool = payload.get("tool")
        arguments = payload.get("input")
        execution = payload.get("execution")
        actor = payload.get("actor")
        if (
            payload.get("contract_version") not in {"1.1", "1.2"}
            or not isinstance(tool, dict)
            or set(tool)
            != {
                "tool_id",
                "version",
                "execution_provider",
                "workflow_id",
                "execution_target_ref",
            }
            or tool.get("execution_provider") != "api"
            or tool.get("workflow_id") is not None
            or not isinstance(tool.get("tool_id"), str)
            or not tool["tool_id"]
            or not isinstance(tool.get("version"), str)
            or not tool["version"]
            or not isinstance(tool.get("execution_target_ref"), str)
            or not tool["execution_target_ref"]
            or len(tool["execution_target_ref"]) > 128
            or not isinstance(arguments, dict)
            or not isinstance(execution, dict)
            or set(execution) != {"idempotency_key", "approval_id"}
            or not isinstance(execution.get("idempotency_key"), str)
            or not 16 <= len(execution["idempotency_key"]) <= 200
            or not isinstance(actor, dict)
            or set(actor) != {"user_id", "role"}
            or not isinstance(actor.get("user_id"), str)
            or not isinstance(actor.get("role"), str)
            or not actor["role"]
            or not isinstance(payload.get("organization_id"), str)
            or not isinstance(payload.get("request_id"), str)
            or not isinstance(payload.get("trace_id"), str)
        ):
            raise ValueError("API executor payload fields are invalid")
        try:
            organization_id = UUID(payload["organization_id"])
            UUID(payload["request_id"])
            UUID(payload["trace_id"])
            UUID(actor["user_id"])
            if execution["approval_id"] is not None:
                UUID(execution["approval_id"])
        except (TypeError, ValueError) as exc:
            raise ValueError("API executor identity or approval scope is invalid") from exc
        json.dumps(arguments, allow_nan=False)
        return (
            organization_id,
            tool["execution_target_ref"],
            payload,
            execution["idempotency_key"],
        )

    async def _validate_public_dns(self, hostname: str, port: int = 443) -> None:
        records = await asyncio.to_thread(
            self._resolver, hostname, port, 0, socket.SOCK_STREAM
        )
        addresses = {record[4][0] for record in records}
        if not addresses:
            raise ValueError("API target hostname did not resolve")
        for address in addresses:
            ip = ipaddress.ip_address(address)
            if not ip.is_global:
                raise ValueError("API target resolved to a non-public IP address")

    async def execute(self, payload: dict[str, Any]) -> ExecutorResult:
        try:
            organization_id, target_ref, validated_payload, idempotency_key = (
                self._parse_payload(payload)
            )
            target = self._targets.get((organization_id, target_ref))
            if target is None:
                return ExecutorResult(
                    status="failed", error_code="API_TARGET_NOT_REGISTERED"
                )
            hostname = urlsplit(target.url).hostname
            if hostname is None:
                return ExecutorResult(status="failed", error_code="API_TARGET_INVALID")
            await self._validate_public_dns(hostname)
            body = json.dumps(
                validated_payload,
                separators=(",", ":"),
                sort_keys=True,
                allow_nan=False,
            ).encode("utf-8")
            if len(body) > target.max_request_bytes:
                return ExecutorResult(
                    status="failed", error_code="API_REQUEST_TOO_LARGE"
                )
        except (TypeError, ValueError, OSError):
            return ExecutorResult(status="failed", error_code="API_PAYLOAD_OR_TARGET_INVALID")

        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Idempotency-Key": idempotency_key,
            target.auth_header_name: target.auth_secret,
        }
        timeout = httpx.Timeout(
            target.timeout_seconds, connect=min(target.timeout_seconds, 5)
        )
        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=False,
                trust_env=False,
                transport=self._transport,
                proxy=self._proxy_url,
            ) as client:
                async with client.stream(
                    "POST", target.url, content=body, headers=headers
                ) as response:
                    if response.status_code < 200 or response.status_code >= 300:
                        return ExecutorResult(
                            status="accepted",
                            message=(
                                "API response was not a definitive successful result; "
                                "reconciliation is required before retry"
                            ),
                        )
                    content_length = response.headers.get("content-length")
                    if content_length is not None:
                        try:
                            if int(content_length) > target.max_response_bytes:
                                return ExecutorResult(
                                    status="accepted",
                                    message=(
                                        "API response exceeded the configured limit; "
                                        "reconciliation is required before retry"
                                    ),
                                )
                        except ValueError:
                            return ExecutorResult(
                                status="accepted",
                                message="API response length was invalid; reconciliation is required before retry",
                            )
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes():
                        total += len(chunk)
                        if total > target.max_response_bytes:
                            return ExecutorResult(
                                status="accepted",
                                message=(
                                        "API response exceeded the configured limit; "
                                        "reconciliation is required before retry"
                                    ),
                            )
                        chunks.append(chunk)
            try:
                decoded = json.loads(b"".join(chunks))
                json.dumps(decoded, allow_nan=False)
                return ExecutorResult.model_validate(decoded)
            except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
                return ExecutorResult(
                    status="accepted",
                    message="API returned an invalid result; reconciliation is required",
                )
        except Exception:  # noqa: BLE001
            # A request may have reached a side-effecting API before its response
            # was lost. Keep the outcome non-terminal to prevent unsafe retries.
            return ExecutorResult(
                status="accepted",
                message="API execution outcome is unknown; reconciliation is required",
            )
