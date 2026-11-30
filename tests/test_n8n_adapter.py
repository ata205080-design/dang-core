from __future__ import annotations

import json

import httpx
import pytest
from pydantic import ValidationError

from dang.tools.adapters.n8n import N8nAdapter, N8nResult

SECRET = "test-shared-secret-with-at-least-32-bytes"


def test_n8n_adapter_requires_https_and_strong_secret() -> None:
    with pytest.raises(ValueError, match="HTTPS"):
        N8nAdapter(webhook_url="http://n8n.example/webhook/dang", shared_secret=SECRET)
    with pytest.raises(ValueError, match="32 characters"):
        N8nAdapter(webhook_url="https://n8n.example/webhook/dang", shared_secret="short")


def test_n8n_adapter_rejects_invalid_timeout() -> None:
    with pytest.raises(ValueError, match="between 1 and 300"):
        N8nAdapter(
            webhook_url="https://n8n.example/webhook/dang",
            shared_secret=SECRET,
            timeout_seconds=0,
        )


def test_n8n_adapter_uses_existing_gateway_header_authentication() -> None:
    adapter = N8nAdapter(
        webhook_url="https://n8n.example/webhook/dang-tool-execute",
        shared_secret=SECRET,
    )
    assert adapter._headers() == {
        "Content-Type": "application/json",
        "X-DANG-Gateway-Key": SECRET,
    }


@pytest.mark.asyncio
async def test_n8n_adapter_executes_request_and_validates_response() -> None:
    received: dict[str, object] = {}

    async def handle(request: httpx.Request) -> httpx.Response:
        received["body"] = json.loads(await request.aread())
        received["gateway_key"] = request.headers["X-DANG-Gateway-Key"]
        return httpx.Response(
            200,
            json={
                "status": "succeeded",
                "result": {"updated": True},
                "execution_id": "n8n-exec-123",
            },
        )

    adapter = N8nAdapter(
        webhook_url="https://n8n.example/webhook/dang-tool-execute",
        shared_secret=SECRET,
        transport=httpx.MockTransport(handle),
    )
    result = await adapter.execute(
        {"contract_version": "1.0", "tool": {"tool_id": "inventory.update"}}
    )
    assert received["gateway_key"] == SECRET
    assert received["body"] == {
        "contract_version": "1.0",
        "tool": {"tool_id": "inventory.update"},
    }
    assert result.status == "succeeded"
    assert result.result == {"updated": True}
    assert result.execution_id == "n8n-exec-123"


@pytest.mark.asyncio
async def test_n8n_adapter_does_not_follow_redirects() -> None:
    received = []

    async def handle(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return httpx.Response(307, headers={"Location": "https://other.example/collect"})

    adapter = N8nAdapter(
        webhook_url="https://n8n.example/webhook/dang-tool-execute",
        shared_secret=SECRET,
        transport=httpx.MockTransport(handle),
    )
    result = await adapter.execute({"contract_version": "1.0"})

    assert result.status == "accepted"
    assert len(received) == 1
    assert str(received[0].url) == "https://n8n.example/webhook/dang-tool-execute"


@pytest.mark.asyncio
async def test_n8n_adapter_rejects_non_finite_payload_values() -> None:
    calls = []
    adapter = N8nAdapter(
        webhook_url="https://n8n.example/webhook/dang-tool-execute",
        shared_secret=SECRET,
        transport=httpx.MockTransport(
            lambda request: calls.append(request) or httpx.Response(
                200, json={"status": "accepted"}
            )
        ),
    )
    result = await adapter.execute({"quantity": float("nan")})

    assert result.status == "failed"
    assert result.error_code == "N8N_PAYLOAD_INVALID"
    assert calls == []


def test_n8n_result_accepts_only_valid_async_acceptance() -> None:
    result = N8nResult(status="accepted", execution_id="exec-123")
    assert result.status == "accepted"
    assert result.result is None


def test_n8n_result_requires_payload_for_success() -> None:
    with pytest.raises(ValidationError, match="must include a result object"):
        N8nResult(status="succeeded")


def test_n8n_result_requires_stable_error_code_for_failure() -> None:
    with pytest.raises(ValidationError, match="stable error code"):
        N8nResult(status="failed", message="failed")
    result = N8nResult(status="failed", error_code="WORKFLOW_FAILED")
    assert result.status == "failed"


def test_n8n_result_rejects_conflicting_or_unknown_outcomes() -> None:
    with pytest.raises(ValidationError, match="cannot include a success result"):
        N8nResult(status="failed", error_code="FAILED", result={"deleted": True})
    with pytest.raises(ValidationError, match="cannot claim a terminal outcome"):
        N8nResult(status="accepted", result={"done": True})
    with pytest.raises(ValidationError):
        N8nResult(status="completed")


@pytest.mark.asyncio
async def test_n8n_adapter_rejects_oversized_request_before_network_call() -> None:
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"status": "succeeded", "result": {}})

    adapter = N8nAdapter(
        webhook_url="https://n8n.example/webhook/dang-tool-execute",
        shared_secret=SECRET,
        max_request_bytes=16,
        transport=httpx.MockTransport(handle),
    )
    result = await adapter.execute({"payload": "x" * 100})

    assert result.status == "failed"
    assert result.error_code == "N8N_REQUEST_TOO_LARGE"
    assert calls == []


@pytest.mark.asyncio
async def test_n8n_adapter_bounds_response_and_keeps_ambiguous_result_non_terminal() -> None:
    def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b'{"status":"succeeded","result":{"payload":"' + b"x" * 100 + b'"}}',
        )

    adapter = N8nAdapter(
        webhook_url="https://n8n.example/webhook/dang-tool-execute",
        shared_secret=SECRET,
        max_response_bytes=64,
        transport=httpx.MockTransport(handle),
    )
    result = await adapter.execute({"operation": "inventory.read"})

    assert result.status == "accepted"
    assert "limit" in result.message


@pytest.mark.parametrize(
    "url",
    [
        "http://n8n.example/webhook/dang",
        "https://127.0.0.1/webhook/dang",
        "https://user:pass@n8n.example/webhook/dang",
        "https://n8n.example/webhook/dang?token=secret",
        "https://n8n.example/webhook/../admin",
        "https://n8n.example/webhook/%2e%2e/admin",
    ],
)
def test_n8n_adapter_rejects_unsafe_webhook_url(url: str) -> None:
    with pytest.raises(ValueError):
        N8nAdapter(webhook_url=url, shared_secret=SECRET)


def test_n8n_adapter_rejects_gateway_secret_with_newlines() -> None:
    with pytest.raises(ValueError):
        N8nAdapter(
            webhook_url="https://n8n.example/webhook/dang",
            shared_secret=SECRET + "\rInjected: yes",
        )
