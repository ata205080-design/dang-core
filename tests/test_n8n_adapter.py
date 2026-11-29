from __future__ import annotations

import json

import httpx
import pytest
from pydantic import ValidationError

from dang.tools.adapters.n8n import N8nAdapter, N8nResult
from dang.tools.contracts import ExternalExecutionUncertain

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
    async def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(307, headers={"Location": "https://other.example/collect"})

    adapter = N8nAdapter(
        webhook_url="https://n8n.example/webhook/dang-tool-execute",
        shared_secret=SECRET,
        transport=httpx.MockTransport(handle),
    )
    with pytest.raises(ExternalExecutionUncertain):
        await adapter.execute({"contract_version": "1.0"})


@pytest.mark.asyncio
async def test_n8n_adapter_rejects_non_finite_payload_values() -> None:
    adapter = N8nAdapter(
        webhook_url="https://n8n.example/webhook/dang-tool-execute",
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


@pytest.mark.asyncio
async def test_n8n_adapter_uses_trusted_per_tool_timeout() -> None:
    observed: dict[str, object] = {}

    async def handle(request: httpx.Request) -> httpx.Response:
        observed["timeout"] = request.extensions["timeout"]
        return httpx.Response(200, json={"status": "succeeded", "result": {"ok": True}})

    adapter = N8nAdapter(
        webhook_url="https://n8n.example/webhook/dang-tool-execute",
        shared_secret=SECRET,
        timeout_seconds=30,
        transport=httpx.MockTransport(handle),
    )
    result = await adapter.execute_with_timeout(
        {"contract_version": "1.0"},
        timeout_seconds=47,
    )

    assert result.status == "succeeded"
    assert observed["timeout"] == {
        "connect": 5,
        "read": 47,
        "write": 47,
        "pool": 47,
    }


@pytest.mark.asyncio
async def test_n8n_adapter_rejects_unbounded_per_tool_timeout() -> None:
    adapter = N8nAdapter(
        webhook_url="https://n8n.example/webhook/dang-tool-execute",
        shared_secret=SECRET,
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={"status": "accepted"})
        ),
    )
    for timeout_seconds in (0, 301):
        with pytest.raises(ValueError, match="between 1 and 300"):
            await adapter.execute_with_timeout(
                {"contract_version": "1.0"},
                timeout_seconds=timeout_seconds,
            )



@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(502, json={"error": "gateway failure"}),
        httpx.Response(200, content=b"not-json"),
        httpx.Response(200, json={"status": "unknown"}),
    ],
)
async def test_n8n_post_response_errors_are_classified_as_uncertain(response):
    adapter = N8nAdapter(
        webhook_url="https://n8n.example/webhook/dang-tool-execute",
        shared_secret=SECRET,
        transport=httpx.MockTransport(lambda _: response),
    )

    with pytest.raises(ExternalExecutionUncertain):
        await adapter.execute({"contract_version": "1.0"})



@pytest.mark.asyncio
async def test_n8n_transport_timeout_is_classified_as_uncertain():
    async def handle(_):
        raise httpx.ReadTimeout("response timed out")

    adapter = N8nAdapter(
        webhook_url="https://n8n.example/webhook/dang-tool-execute",
        shared_secret=SECRET,
        transport=httpx.MockTransport(handle),
    )

    with pytest.raises(ExternalExecutionUncertain):
        await adapter.execute({"contract_version": "1.0"})
