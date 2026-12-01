from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from jsonschema.exceptions import SchemaError
from jsonschema.exceptions import ValidationError as JsonSchemaValidationError
from jsonschema.validators import validator_for

from dang.tools.contracts import ExecutorResult


_MCP_PROTOCOL_VERSION = "2025-06-18"
_TOOL_NAME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")


@dataclass(frozen=True, slots=True)
class McpTarget:
    """Fixed server-side MCP endpoint and DANG-tool-to-MCP-tool bindings."""

    organization_id: UUID
    url: str
    allowed_hostname: str
    auth_header_name: str
    auth_secret: str = field(repr=False)
    tool_bindings: Mapping[str, str] = field(repr=False)
    timeout_seconds: int = 20
    max_request_bytes: int = 1_048_576
    max_response_bytes: int = 1_048_576

    def __post_init__(self) -> None:
        if not isinstance(self.organization_id, UUID):
            raise TypeError("MCP target organization_id must be a UUID")
        if (
            not isinstance(self.url, str)
            or not isinstance(self.allowed_hostname, str)
            or not isinstance(self.auth_secret, str)
        ):
            raise TypeError("MCP target URL, hostname, and secret must be strings")
        parsed = urlsplit(self.url)
        hostname = (parsed.hostname or "").lower().rstrip(".")
        allowed = self.allowed_hostname.lower().rstrip(".")
        try:
            ipaddress.ip_address(hostname)
        except ValueError:
            pass
        else:
            raise ValueError("MCP target must use a DNS hostname, not an IP literal")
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
            raise ValueError("MCP target must be a fixed HTTPS URL on its exact allowed host")
        if (
            not isinstance(self.auth_header_name, str)
            or re.fullmatch(
                r"(?:Authorization|X-[A-Za-z0-9-]{1,60})",
                self.auth_header_name,
            )
            is None
        ):
            raise ValueError("MCP authentication header name is not allowed")
        if (
            len(self.auth_secret) < 16
            or len(self.auth_secret) > 4096
            or "\r" in self.auth_secret
            or "\n" in self.auth_secret
        ):
            raise ValueError("MCP target secret is invalid")
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, int)
            or not 1 <= self.timeout_seconds <= 120
        ):
            raise ValueError("MCP timeout must be between 1 and 120 seconds")
        for value, label in (
            (self.max_request_bytes, "request"),
            (self.max_response_bytes, "response"),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 4_194_304:
                raise ValueError(f"MCP {label} limit must be between 1 byte and 4 MiB")
        if not isinstance(self.tool_bindings, Mapping) or not self.tool_bindings:
            raise ValueError("MCP target must define at least one explicit tool binding")
        if len(self.tool_bindings) > 200:
            raise ValueError("MCP target may define at most 200 tool bindings")
        remote_names: set[str] = set()
        for tool_id, remote_name in self.tool_bindings.items():
            if (
                not isinstance(tool_id, str)
                or re.fullmatch(r"[a-z][a-z0-9_.-]{2,127}", tool_id) is None
                or not isinstance(remote_name, str)
                or _TOOL_NAME_PATTERN.fullmatch(remote_name) is None
                or remote_name in remote_names
            ):
                raise ValueError("MCP tool bindings contain an invalid or duplicate name")
            remote_names.add(remote_name)
        object.__setattr__(
            self, "tool_bindings", MappingProxyType(dict(self.tool_bindings))
        )


class McpFunctionExecutor:
    """Execute only explicitly bound tools on a tenant-scoped MCP HTTP endpoint.

    Supports Streamable HTTP JSON and SSE response modes. Production egress
    policy is still required to prevent DNS rebinding between resolution and
    connection.
    """

    def __init__(
        self,
        targets: Mapping[tuple[UUID, str], McpTarget],
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        proxy_url: str | None = None,
        resolver: Callable[..., Any] = socket.getaddrinfo,
    ) -> None:
        if not targets:
            raise ValueError("At least one MCP target must be explicitly configured")
        for target_key, target in targets.items():
            if (
                not isinstance(target_key, tuple)
                or len(target_key) != 2
                or not isinstance(target_key[0], UUID)
                or not isinstance(target_key[1], str)
                or _TOOL_NAME_PATTERN.fullmatch(target_key[1]) is None
                or not isinstance(target, McpTarget)
                or target.organization_id != target_key[0]
            ):
                raise ValueError("MCP targets must use valid tenant-scoped references")
        self._targets = dict(targets)
        self._transport = transport
        self._proxy_url = proxy_url
        self._resolver = resolver

    @staticmethod
    def _parse_payload(payload: dict[str, Any]) -> tuple[UUID, str, str, dict[str, Any], str]:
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
            raise ValueError("MCP executor payload does not match the supported contract")
        actor = payload.get("actor")
        tool = payload.get("tool")
        arguments = payload.get("input")
        execution = payload.get("execution")
        if (
            payload.get("contract_version") != "1.2"
            or not isinstance(actor, dict)
            or set(actor) != {"user_id", "role"}
            or not isinstance(actor.get("user_id"), str)
            or not isinstance(actor.get("role"), str)
            or not actor["role"]
            or not isinstance(tool, dict)
            or set(tool)
            != {
                "tool_id",
                "version",
                "execution_provider",
                "workflow_id",
                "execution_target_ref",
            }
            or tool.get("execution_provider") != "mcp"
            or tool.get("workflow_id") is not None
            or not isinstance(tool.get("tool_id"), str)
            or re.fullmatch(r"[a-z][a-z0-9_.-]{2,127}", tool["tool_id"]) is None
            or not isinstance(tool.get("version"), str)
            or not tool["version"]
            or not isinstance(tool.get("execution_target_ref"), str)
            or _TOOL_NAME_PATTERN.fullmatch(tool["execution_target_ref"]) is None
            or not isinstance(arguments, dict)
            or not isinstance(execution, dict)
            or set(execution) != {"idempotency_key", "approval_id"}
            or not isinstance(execution.get("idempotency_key"), str)
            or not 16 <= len(execution["idempotency_key"]) <= 200
            or not isinstance(payload.get("organization_id"), str)
            or not isinstance(payload.get("request_id"), str)
            or not isinstance(payload.get("trace_id"), str)
        ):
            raise ValueError("MCP executor payload fields are invalid")
        try:
            organization_id = UUID(payload["organization_id"])
            UUID(payload["request_id"])
            UUID(payload["trace_id"])
            UUID(actor["user_id"])
            if execution["approval_id"] is not None:
                UUID(execution["approval_id"])
            json.dumps(arguments, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError("MCP executor identity, approval, or input is invalid") from exc
        return (
            organization_id,
            tool["execution_target_ref"],
            tool["tool_id"],
            arguments,
            execution["idempotency_key"],
        )

    async def _validate_public_dns(self, hostname: str) -> None:
        records = await asyncio.to_thread(
            self._resolver, hostname, 443, 0, socket.SOCK_STREAM
        )
        addresses = {record[4][0] for record in records}
        if not addresses:
            raise ValueError("MCP target hostname did not resolve")
        for address in addresses:
            if not ipaddress.ip_address(address).is_global:
                raise ValueError("MCP target resolved to a non-public IP address")

    @staticmethod
    def _rpc_body(request_id: int, method: str, params: dict[str, Any]) -> bytes:
        return json.dumps(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": method,
                "params": params,
            },
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        ).encode("utf-8")

    async def _post(
        self,
        client: httpx.AsyncClient,
        target: McpTarget,
        body: bytes,
        *,
        session_id: str | None = None,
        notification: bool = False,
        idempotency_key: str | None = None,
        expected_id: int | None = None,
    ) -> tuple[dict[str, Any] | None, str | None]:
        if len(body) > target.max_request_bytes:
            raise ValueError("MCP request exceeds the configured limit")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": _MCP_PROTOCOL_VERSION,
            target.auth_header_name: target.auth_secret,
        }
        if session_id is not None:
            headers["MCP-Session-Id"] = session_id
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key
        async with client.stream("POST", target.url, content=body, headers=headers) as response:
            if response.status_code in {301, 302, 303, 307, 308}:
                raise ValueError("MCP endpoint redirects are not allowed")
            returned_session = response.headers.get("MCP-Session-Id", session_id)
            if returned_session is not None and (
                not returned_session
                or len(returned_session) > 256
                or any(ord(char) < 33 or ord(char) > 126 for char in returned_session)
            ):
                raise ValueError("MCP server returned an invalid session identifier")
            if notification and response.status_code == 202:
                return None, returned_session
            if response.status_code != 200:
                raise ValueError("MCP endpoint returned an unexpected HTTP status")
            content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
            length = response.headers.get("content-length")
            if length is not None and int(length) > target.max_response_bytes:
                raise ValueError("MCP response exceeds the configured limit")
            if content_type == "application/json":
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > target.max_response_bytes:
                        raise ValueError("MCP response exceeds the configured limit")
                    chunks.append(chunk)
                decoded = json.loads(b"".join(chunks))
            elif content_type == "text/event-stream" and expected_id is not None:
                decoded = await self._read_sse_response(
                    response,
                    max_bytes=target.max_response_bytes,
                    expected_id=expected_id,
                )
            else:
                raise ValueError("MCP endpoint returned an unsupported response content type")
            json.dumps(decoded, allow_nan=False)
            if not isinstance(decoded, dict) or decoded.get("jsonrpc") != "2.0":
                raise ValueError("MCP response is not a JSON-RPC 2.0 object")
            return decoded, returned_session

    @staticmethod
    async def _read_sse_response(
        response: httpx.Response,
        *,
        max_bytes: int,
        expected_id: int,
    ) -> dict[str, Any]:
        buffer = bytearray()
        data_lines: list[str] = []
        event_name = "message"
        total_bytes = 0

        def finish_event() -> dict[str, Any] | None:
            nonlocal data_lines, event_name
            result = None
            if data_lines and event_name in {"", "message"}:
                result = json.loads("\n".join(data_lines))
                if not isinstance(result, dict):
                    raise ValueError("MCP SSE message is not a JSON object")
                if result.get("id") != expected_id:
                    result = None
            data_lines = []
            event_name = "message"
            return result

        def process_line(raw_line: bytes) -> dict[str, Any] | None:
            nonlocal event_name
            if raw_line.endswith(b"\r"):
                raw_line = raw_line[:-1]
            line = raw_line.decode("utf-8")
            if not line:
                return finish_event()
            if line.startswith(":"):
                return None
            field_name, separator, field_value = line.partition(":")
            if separator and field_value.startswith(" "):
                field_value = field_value[1:]
            if field_name == "event":
                event_name = field_value
            elif field_name == "data":
                data_lines.append(field_value)
            return None

        async for chunk in response.aiter_bytes():
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                raise ValueError("MCP SSE response exceeds the configured limit")
            buffer.extend(chunk)
            while True:
                newline = buffer.find(b"\n")
                if newline < 0:
                    break
                raw_line = bytes(buffer[:newline])
                del buffer[: newline + 1]
                message = process_line(raw_line)
                if message is not None:
                    return message
        if buffer:
            message = process_line(bytes(buffer))
            if message is not None:
                return message
        message = finish_event()
        if message is None:
            raise ValueError("MCP SSE stream ended without the matching JSON-RPC response")
        return message

    @staticmethod
    def _result(response: dict[str, Any] | None, request_id: int) -> dict[str, Any]:
        if (
            not isinstance(response, dict)
            or response.get("id") != request_id
            or "error" in response
            or not isinstance(response.get("result"), dict)
        ):
            raise ValueError("MCP server returned an invalid or failed JSON-RPC result")
        return response["result"]

    @staticmethod
    def _validate_remote_schema(schema: Any, arguments: dict[str, Any]) -> None:
        if not isinstance(schema, dict) or schema.get("type") != "object":
            raise ValueError("MCP server tool schema must be a JSON object schema")

        encoded_schema = json.dumps(schema, allow_nan=False).encode("utf-8")
        if len(encoded_schema) > 131_072:
            raise ValueError("MCP remote tool schema exceeds 128 KiB")

        visited_nodes = 0

        def reject_external_refs(node: Any, depth: int = 0) -> None:
            nonlocal visited_nodes
            visited_nodes += 1
            if depth > 32 or visited_nodes > 10_000:
                raise ValueError("MCP remote tool schema exceeds structural limits")
            if isinstance(node, dict):
                for key, value in node.items():
                    if (
                        key in {"$ref", "$dynamicRef"}
                        and isinstance(value, str)
                        and not value.startswith("#")
                    ):
                        raise ValueError("MCP tool schemas cannot use external references")
                    reject_external_refs(value, depth + 1)
            elif isinstance(node, list):
                for value in node:
                    reject_external_refs(value, depth + 1)

        reject_external_refs(schema)
        try:
            validator = validator_for(schema)
            validator.check_schema(schema)
            validator(schema).validate(arguments)
        except (SchemaError, JsonSchemaValidationError) as exc:
            raise ValueError("MCP arguments do not satisfy the remote tool schema") from exc

    async def execute(self, payload: dict[str, Any]) -> ExecutorResult:
        try:
            organization_id, target_ref, tool_id, arguments, idempotency_key = (
                self._parse_payload(payload)
            )
            target = self._targets.get((organization_id, target_ref))
            if target is None:
                return ExecutorResult(status="failed", error_code="MCP_TARGET_NOT_REGISTERED")
            remote_tool_name = target.tool_bindings.get(tool_id)
            if remote_tool_name is None:
                return ExecutorResult(status="failed", error_code="MCP_TOOL_NOT_ALLOWLISTED")
            hostname = urlsplit(target.url).hostname
            if hostname is None:
                return ExecutorResult(status="failed", error_code="MCP_TARGET_INVALID")
            await self._validate_public_dns(hostname)
        except (TypeError, ValueError, OSError):
            return ExecutorResult(status="failed", error_code="MCP_PAYLOAD_OR_TARGET_INVALID")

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
                try:
                    initialize_body = self._rpc_body(
                        1,
                        "initialize",
                        {
                            "protocolVersion": _MCP_PROTOCOL_VERSION,
                            "capabilities": {},
                            "clientInfo": {"name": "dang-core", "version": "0.1.0"},
                        },
                    )
                    initialize_response, session_id = await self._post(
                        client, target, initialize_body, expected_id=1
                    )
                    initialize_result = self._result(initialize_response, 1)
                    if initialize_result.get("protocolVersion") != _MCP_PROTOCOL_VERSION:
                        raise ValueError(
                            "MCP server did not negotiate the requested protocol version"
                        )
                    capabilities = initialize_result.get("capabilities")
                    if (
                        not isinstance(capabilities, dict)
                        or not isinstance(capabilities.get("tools"), dict)
                    ):
                        raise TypeError("MCP server does not advertise tool capability")
                    if not isinstance(initialize_result.get("serverInfo"), dict):
                        raise TypeError("MCP initialize response omitted server information")
                    initialized_body = json.dumps(
                        {"jsonrpc": "2.0", "method": "notifications/initialized"},
                        separators=(",", ":"),
                    ).encode("utf-8")
                    await self._post(
                        client,
                        target,
                        initialized_body,
                        session_id=session_id,
                        notification=True,
                    )
                    remote_tools: list[dict[str, Any]] = []
                    cursor = None
                    seen_cursors: set[str] = set()
                    for page_index in range(10):
                        list_params = {"cursor": cursor} if cursor is not None else {}
                        list_body = self._rpc_body(
                            2 + page_index, "tools/list", list_params
                        )
                        list_response, session_id = await self._post(
                            client,
                            target,
                            list_body,
                            session_id=session_id,
                            expected_id=2 + page_index,
                        )
                        listed = self._result(list_response, 2 + page_index)
                        page_tools = listed.get("tools")
                        if not isinstance(page_tools, list) or any(
                            not isinstance(item, dict) for item in page_tools
                        ):
                            raise ValueError("MCP server returned an invalid tool catalog")
                        remote_tools.extend(page_tools)
                        if len(remote_tools) > 1000:
                            raise ValueError("MCP server tool catalog exceeds its limit")
                        catalog_size = len(
                            json.dumps(remote_tools, allow_nan=False).encode("utf-8")
                        )
                        if catalog_size > target.max_response_bytes:
                            raise ValueError("MCP server tool catalog exceeds its byte limit")
                        next_cursor = listed.get("nextCursor")
                        if next_cursor is None:
                            break
                        if (
                            not isinstance(next_cursor, str)
                            or not next_cursor
                            or len(next_cursor) > 512
                            or next_cursor in seen_cursors
                        ):
                            raise ValueError("MCP server returned an invalid pagination cursor")
                        seen_cursors.add(next_cursor)
                        cursor = next_cursor
                    else:
                        raise ValueError("MCP server tool catalog exceeded the page limit")
                    matching = [
                        item for item in remote_tools if item.get("name") == remote_tool_name
                    ]
                    if len(matching) != 1:
                        raise ValueError("Allowlisted MCP tool is missing or ambiguous")
                    self._validate_remote_schema(matching[0].get("inputSchema"), arguments)
                except Exception:  # noqa: BLE001
                    return ExecutorResult(
                        status="failed",
                        error_code="MCP_HANDSHAKE_OR_TOOL_VALIDATION_FAILED",
                    )

                try:
                    call_body = self._rpc_body(
                        100,
                        "tools/call",
                        {"name": remote_tool_name, "arguments": arguments},
                    )
                    call_response, _ = await self._post(
                        client,
                        target,
                        call_body,
                        session_id=session_id,
                        idempotency_key=idempotency_key,
                        expected_id=100,
                    )
                    call_result = self._result(call_response, 100)
                    if call_result.get("isError") is True:
                        return ExecutorResult(
                            status="accepted",
                            message="MCP tool reported an error; reconcile before retry",
                        )
                    if (
                        ("content" not in call_result and "structuredContent" not in call_result)
                        or (
                            "content" in call_result
                            and not isinstance(call_result["content"], list)
                        )
                        or (
                            "structuredContent" in call_result
                            and not isinstance(call_result["structuredContent"], dict)
                        )
                        or (
                            "isError" in call_result
                            and not isinstance(call_result["isError"], bool)
                        )
                    ):
                        raise ValueError("MCP tool result does not match the supported shape")
                    safe_result = {
                        key: value
                        for key, value in call_result.items()
                        if key in {"content", "structuredContent", "isError"}
                    }
                    json.dumps(safe_result, allow_nan=False)
                    return ExecutorResult(status="succeeded", result=safe_result)
                except Exception:  # noqa: BLE001
                    return ExecutorResult(
                        status="accepted",
                        message="MCP execution outcome is unknown; reconciliation is required",
                    )
        except Exception:  # noqa: BLE001
            return ExecutorResult(
                status="failed",
                error_code="MCP_TRANSPORT_INITIALIZATION_FAILED",
            )
