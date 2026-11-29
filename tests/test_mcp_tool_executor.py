from __future__ import annotations

import json
import socket
from uuid import UUID, uuid4

import httpx
import pytest

from dang.tools.adapters.mcp import McpFunctionExecutor, McpTarget


def make_payload(*, target_ref: str = "mcp-inventory-v1") -> dict:
    organization_id = uuid4()
    return {
        "contract_version": "1.2",
        "request_id": str(uuid4()),
        "trace_id": str(uuid4()),
        "organization_id": str(organization_id),
        "actor": {"user_id": str(uuid4()), "role": "operator"},
        "tool": {
            "tool_id": "inventory.adjust",
            "version": "1.0.0",
            "execution_provider": "mcp",
            "workflow_id": None,
            "execution_target_ref": target_ref,
        },
        "input": {"sku": "SKU-1", "quantity": 3},
        "execution": {
            "idempotency_key": "mcp-executor-test-0001",
            "approval_id": None,
        },
    }


def public_resolver(host, port, family, socktype):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


def private_resolver(host, port, family, socktype):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]


def make_target(organization_id: UUID, **overrides) -> McpTarget:
    values = {
        "organization_id": organization_id,
        "url": "https://mcp.example.com/mcp",
        "allowed_hostname": "mcp.example.com",
        "auth_header_name": "Authorization",
        "auth_secret": "Bearer server-side-mcp-secret",
        "tool_bindings": {"inventory.adjust": "adjust_stock"},
    }
    values.update(overrides)
    return McpTarget(**values)


def rpc_response(request_id: int, result: dict, *, session: str = "session-123"):
    return httpx.Response(
        200,
        headers={
            "Content-Type": "application/json",
            "MCP-Session-Id": session,
        },
        json={"jsonrpc": "2.0", "id": request_id, "result": result},
    )


def executor_for(payload: dict, handler, *, target=None, resolver=public_resolver):
    key = (UUID(payload["organization_id"]), payload["tool"]["execution_target_ref"])
    configured_target = target or make_target(UUID(payload["organization_id"]))
    return McpFunctionExecutor(
        {key: configured_target},
        transport=httpx.MockTransport(handler),
        resolver=resolver,
    )


def successful_mcp_handler(observed: list[dict]):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        observed.append(
            {
                "method": body.get("method"),
                "headers": dict(request.headers),
                "body": body,
            }
        )
        if body.get("method") == "initialize":
            return rpc_response(
                1,
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "inventory-mcp", "version": "1.0"},
                },
            )
        if body.get("method") == "notifications/initialized":
            return httpx.Response(202, headers={"MCP-Session-Id": "session-123"})
        if body.get("method") == "tools/list":
            return rpc_response(
                2,
                {
                    "tools": [
                        {
                            "name": "adjust_stock",
                            "description": "Adjust inventory quantity",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "sku": {"type": "string"},
                                    "quantity": {"type": "integer"},
                                },
                                "required": ["sku", "quantity"],
                                "additionalProperties": False,
                            },
                        }
                    ]
                },
            )
        if body.get("method") == "tools/call":
            return rpc_response(
                100,
                {
                    "content": [{"type": "text", "text": "Updated"}],
                    "structuredContent": {"updated": 3},
                    "isError": False,
                },
            )
        return httpx.Response(400)

    return handler


@pytest.mark.asyncio
async def test_mcp_executor_initializes_lists_and_calls_only_bound_tool():
    payload = make_payload()
    observed = []
    executor = executor_for(payload, successful_mcp_handler(observed))

    result = await executor.execute(payload)

    assert result.status == "succeeded"
    assert result.result["structuredContent"] == {"updated": 3}
    assert [item["method"] for item in observed] == [
        "initialize",
        "notifications/initialized",
        "tools/list",
        "tools/call",
    ]
    call = observed[-1]
    assert call["body"]["params"]["name"] == "adjust_stock"
    assert call["body"]["params"]["arguments"] == {
        "sku": "SKU-1",
        "quantity": 3,
    }
    assert call["headers"]["authorization"] == "Bearer server-side-mcp-secret"
    assert call["headers"]["mcp-session-id"] == "session-123"
    assert call["headers"]["idempotency-key"] == "mcp-executor-test-0001"


@pytest.mark.asyncio
async def test_mcp_executor_rejects_unbound_dang_tool_before_network():
    payload = make_payload()
    payload["tool"]["tool_id"] = "inventory.delete"
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(500)

    executor = executor_for(payload, handler)
    result = await executor.execute(payload)

    assert result.status == "failed"
    assert result.error_code == "MCP_TOOL_NOT_ALLOWLISTED"
    assert calls == []


@pytest.mark.asyncio
async def test_mcp_executor_scopes_target_reference_to_organization():
    payload = make_payload()
    other_org = uuid4()
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(500)

    executor = McpFunctionExecutor(
        {
            (other_org, "mcp-inventory-v1"): make_target(other_org),
        },
        transport=httpx.MockTransport(handler),
        resolver=public_resolver,
    )
    result = await executor.execute(payload)

    assert result.status == "failed"
    assert result.error_code == "MCP_TARGET_NOT_REGISTERED"
    assert calls == []


@pytest.mark.asyncio
async def test_mcp_executor_rejects_private_dns_before_connecting():
    payload = make_payload()
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(500)

    executor = executor_for(payload, handler, resolver=private_resolver)
    result = await executor.execute(payload)

    assert result.status == "failed"
    assert result.error_code == "MCP_PAYLOAD_OR_TARGET_INVALID"
    assert calls == []


@pytest.mark.asyncio
async def test_mcp_executor_validates_server_tool_schema_before_call():
    payload = make_payload()
    observed = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        observed.append(body["method"])
        response = successful_mcp_handler([])(request)
        if body["method"] == "tools/list":
            return rpc_response(
                2,
                {
                    "tools": [
                        {
                            "name": "adjust_stock",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"sku": {"type": "string"}},
                                "required": ["sku", "quantity"],
                                "additionalProperties": False,
                            },
                        }
                    ]
                },
            )
        return response

    executor = executor_for(payload, handler)
    result = await executor.execute(payload)

    assert result.status == "failed"
    assert result.error_code == "MCP_HANDSHAKE_OR_TOOL_VALIDATION_FAILED"
    assert "tools/call" not in observed


@pytest.mark.asyncio
async def test_mcp_executor_marks_call_redirect_as_unknown_outcome():
    payload = make_payload()
    observed = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        observed.append(body["method"])
        if body["method"] == "tools/call":
            return httpx.Response(
                307,
                headers={"Location": "https://attacker.example/mcp"},
            )
        return successful_mcp_handler([])(request)

    executor = executor_for(payload, handler)
    result = await executor.execute(payload)

    assert result.status == "accepted"
    assert observed[-1] == "tools/call"


@pytest.mark.asyncio
async def test_mcp_executor_marks_lost_tool_call_response_as_unknown():
    payload = make_payload()
    observed = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        observed.append(body["method"])
        if body["method"] == "tools/call":
            raise httpx.ReadTimeout("response lost")
        return successful_mcp_handler([])(request)

    executor = executor_for(payload, handler)
    result = await executor.execute(payload)

    assert result.status == "accepted"
    assert "reconciliation" in result.message
    assert observed[-1] == "tools/call"


@pytest.mark.asyncio
async def test_mcp_executor_supports_bounded_sse_responses_and_ignores_progress_events():
    payload = make_payload()
    observed = []

    def sse_response(request_id: int, result: dict) -> httpx.Response:
        progress = {
            "jsonrpc": "2.0",
            "method": "notifications/progress",
            "params": {"progress": 1},
        }
        final = {"jsonrpc": "2.0", "id": request_id, "result": result}
        content = (
            "event: message\\ndata: "
            + json.dumps(progress)
            + "\\n\\nevent: message\\ndata: "
            + json.dumps(final)
            + "\\n\\n"
        )
        return httpx.Response(
            200,
            headers={
                "Content-Type": "text/event-stream",
                "MCP-Session-Id": "sse-session",
            },
            content=content.encode("utf-8"),
        )

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        observed.append(body["method"])
        if body["method"] == "initialize":
            return sse_response(
                1,
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "inventory-mcp", "version": "1.0"},
                },
            )
        if body["method"] == "notifications/initialized":
            return httpx.Response(202)
        if body["method"] == "tools/list":
            return sse_response(
                2,
                {
                    "tools": [
                        {
                            "name": "adjust_stock",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "sku": {"type": "string"},
                                    "quantity": {"type": "integer"},
                                },
                                "required": ["sku", "quantity"],
                                "additionalProperties": False,
                            },
                        }
                    ]
                },
            )
        if body["method"] == "tools/call":
            return sse_response(
                100,
                {"structuredContent": {"updated": 3}, "isError": False},
            )
        return httpx.Response(400)

    executor = executor_for(payload, handler)
    result = await executor.execute(payload)

    assert result.status == "succeeded"
    assert result.result["structuredContent"] == {"updated": 3}
    assert observed == [
        "initialize",
        "notifications/initialized",
        "tools/list",
        "tools/call",
    ]


def test_mcp_target_rejects_unsafe_urls_and_duplicate_remote_bindings():
    with pytest.raises(ValueError):
        make_target(uuid4(), url="http://mcp.example.com/mcp")
    with pytest.raises(ValueError):
        make_target(
            uuid4(),
            tool_bindings={
                "inventory.adjust": "shared_remote_tool",
                "inventory.read": "shared_remote_tool",
            },
        )


def test_mcp_executor_requires_explicit_target_catalog():
    with pytest.raises(ValueError, match="explicitly configured"):
        McpFunctionExecutor({})


@pytest.mark.asyncio
async def test_mcp_executor_follows_bounded_tools_list_pagination():
    payload = make_payload()
    methods = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        methods.append((body.get("method"), body.get("params")))
        if body.get("method") == "initialize":
            return rpc_response(
                1,
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "inventory-mcp", "version": "1.0"},
                },
            )
        if body.get("method") == "notifications/initialized":
            return httpx.Response(202)
        if body.get("method") == "tools/list" and body["id"] == 2:
            return rpc_response(
                2,
                {"tools": [], "nextCursor": "page-2"},
            )
        if body.get("method") == "tools/list" and body["id"] == 3:
            return rpc_response(
                3,
                {
                    "tools": [
                        {
                            "name": "adjust_stock",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "sku": {"type": "string"},
                                    "quantity": {"type": "integer"},
                                },
                                "required": ["sku", "quantity"],
                                "additionalProperties": False,
                            },
                        }
                    ]
                },
            )
        if body.get("method") == "tools/call":
            return rpc_response(
                100,
                {"structuredContent": {"updated": 3}, "isError": False},
            )
        return httpx.Response(400)

    executor = executor_for(payload, handler)
    result = await executor.execute(payload)

    assert result.status == "succeeded"
    list_requests = [entry for entry in methods if entry[0] == "tools/list"]
    assert list_requests == [
        ("tools/list", {}),
        ("tools/list", {"cursor": "page-2"}),
    ]


def test_mcp_target_freezes_tool_binding_map():
    bindings = {"inventory.adjust": "adjust_stock"}
    target = make_target(uuid4(), tool_bindings=bindings)
    bindings["inventory.delete"] = "delete_stock"
    assert dict(target.tool_bindings) == {"inventory.adjust": "adjust_stock"}
    with pytest.raises(TypeError):
        target.tool_bindings["inventory.delete"] = "delete_stock"
