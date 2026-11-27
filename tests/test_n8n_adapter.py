from __future__ import annotations

import hashlib
import hmac
import json

import httpx
import pytest

from dang.tools.adapters.n8n import N8nAdapter, N8nResult
from pydantic import ValidationError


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


def test_n8n_adapter_sends_existing_gateway_auth_header_and_hmac() -> None:
    adapter = N8nAdapter(
        webhook_url="https://n8n.example/webhook/dang",
        shared_secret=SECRET,
    )
    body = b'{"contract_version":"1.0"}'
    timestamp = "1795766400"

    headers = adapter._headers(body, timestamp)

    expected = hmac.new(
        SECRET.encode(),
        timestamp.encode("ascii") + b"." + body,
        hashlib.sha256,
    ).hexdigest()
    assert headers["X-DANG-Gateway-Key"] == SECRET
    assert headers["X-DANG-Timestamp"] == timestamp
    assert headers["X-DANG-Signature"] == expected


@pytest.mark.asyncio
async def test_n8n_adapter_executes_signed_request_and_validates_response() -> None:
    received: dict[str, object] = {}

    async def handle(request: httpx.Request) -> httpx.Response:
        received["body"] = json.loads(await request.aread())
        received["gateway_key"] = request.headers["X-DANG-Gateway-Key"]
        received["signature"] = request.headers["X-DANG-Signature"]
        return httpx.Response(
            200,
            json={
                "status": "succeeded",
                "result": {"updated": True},
                "execution_id": "n8n-exec-123",
            },
        )

    adapter = N8nAdapter(
        webhook_url="https://n8n.example/webhook/dang",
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
    assert isinstance(received["signature"], str)
    assert result.status == "succeeded"
    assert result.result == {"updated": True}
    assert result.execution_id == "n8n-exec-123"


@pytest.mark.asyncio
async def test_n8n_adapter_does_not_follow_redirects() -> None:
    async def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(307, headers={"Location": "https://other.example/collect"})

    adapter = N8nAdapter(
        webhook_url="https://n8n.example/webhook/dang",
        shared_secret=SECRET,
        transport=httpx.MockTransport(handle),
    )

    with pytest.raises(httpx.HTTPStatusError):
        await adapter.execute({"contract_version": "1.0"})


@pytest.mark.asyncio
async def test_n8n_adapter_rejects_non_finite_payload_values() -> None:
    adapter = N8nAdapter(
        webhook_url="https://n8n.example/webhook/dang",
        shared_secret=SECRET,
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={"status": "accepted"})
        ),
    )

    with pytest.raises(ValueError, match="Out of range float values"):
        await adapter.execute({"quantity": float("nan")})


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
