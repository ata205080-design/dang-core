from __future__ import annotations

import json
import socket
from uuid import UUID, uuid4

import httpx
import pytest

from dang.tools.adapters.api import ApiFunctionExecutor, ApiTarget


def make_payload(*, target_ref: str = "inventory-api-v1") -> dict:
    organization_id = uuid4()
    return {
        "contract_version": "1.1",
        "request_id": str(uuid4()),
        "trace_id": str(uuid4()),
        "organization_id": str(organization_id),
        "actor": {"user_id": str(uuid4()), "role": "operator"},
        "tool": {
            "tool_id": "inventory.adjust",
            "version": "1.0.0",
            "execution_provider": "api",
            "workflow_id": None,
            "execution_target_ref": target_ref,
        },
        "input": {"sku": "SKU-1", "quantity": 3},
        "execution": {"idempotency_key": "api-executor-test-0001", "approval_id": None},
    }


def public_resolver(host, port, family, socktype):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


def private_resolver(host, port, family, socktype):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]


def make_target(organization_id: UUID, **overrides) -> ApiTarget:
    values = {
        "organization_id": organization_id,
        "url": "https://inventory.example.com/v1/tools/execute",
        "allowed_hostname": "inventory.example.com",
        "auth_header_name": "X-API-Key",
        "auth_secret": "server-side-test-secret",
    }
    values.update(overrides)
    return ApiTarget(**values)


def executor_for(payload: dict, target: ApiTarget, handler, resolver=public_resolver):
    key = (UUID(payload["organization_id"]), payload["tool"]["execution_target_ref"])
    return ApiFunctionExecutor(
        {key: target},
        transport=httpx.MockTransport(handler),
        resolver=resolver,
    )


@pytest.mark.asyncio
async def test_api_executor_calls_only_org_configured_target_and_validates_result():
    observed = {}
    payload = make_payload()

    def handler(request: httpx.Request) -> httpx.Response:
        observed["url"] = str(request.url)
        observed["auth"] = request.headers["X-API-Key"]
        observed["idempotency"] = request.headers["Idempotency-Key"]
        observed["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"status": "succeeded", "result": {"updated": 3}},
        )

    executor = executor_for(payload, make_target(UUID(payload["organization_id"])), handler)
    result = await executor.execute(payload)

    assert result.status == "succeeded"
    assert result.result == {"updated": 3}
    assert observed["url"] == "https://inventory.example.com/v1/tools/execute"
    assert observed["auth"] == "server-side-test-secret"
    assert observed["idempotency"] == "api-executor-test-0001"
    assert observed["body"]["tool"]["execution_target_ref"] == "inventory-api-v1"


@pytest.mark.asyncio
async def test_api_executor_accepts_durable_v1_2_provider_target_payload():
    payload = make_payload()
    payload["contract_version"] = "1.2"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"status": "succeeded", "result": {"durable": True}},
        )

    executor = executor_for(payload, make_target(UUID(payload["organization_id"])), handler)
    result = await executor.execute(payload)

    assert result.status == "succeeded"
    assert result.result == {"durable": True}


@pytest.mark.asyncio
async def test_api_executor_never_accepts_model_supplied_url_or_unknown_target():
    calls = []
    payload = make_payload(target_ref="https://attacker.example/")

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"status": "succeeded", "result": {}})

    trusted_key = (UUID(payload["organization_id"]), "inventory-api-v1")
    executor = ApiFunctionExecutor(
        {trusted_key: make_target(UUID(payload["organization_id"]))},
        transport=httpx.MockTransport(handler),
        resolver=public_resolver,
    )
    result = await executor.execute(payload)

    assert result.status == "failed"
    assert result.error_code == "API_TARGET_NOT_REGISTERED"
    assert calls == []


@pytest.mark.asyncio
async def test_api_executor_rejects_private_dns_before_network_request():
    calls = []
    payload = make_payload()

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"status": "succeeded", "result": {}})

    executor = executor_for(
        payload,
        make_target(UUID(payload["organization_id"])),
        handler,
        resolver=private_resolver,
    )
    result = await executor.execute(payload)

    assert result.status == "failed"
    assert result.error_code == "API_PAYLOAD_OR_TARGET_INVALID"
    assert calls == []


@pytest.mark.asyncio
async def test_api_executor_does_not_follow_redirects_and_marks_outcome_ambiguous():
    calls = []
    payload = make_payload()

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(307, headers={"Location": "https://other.example/execute"})

    executor = executor_for(payload, make_target(UUID(payload["organization_id"])), handler)
    result = await executor.execute(payload)

    assert result.status == "accepted"
    assert len(calls) == 1
    assert str(calls[0].url) == "https://inventory.example.com/v1/tools/execute"


@pytest.mark.asyncio
async def test_api_executor_rejects_oversized_request_before_network_call():
    payload = make_payload()
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"status": "succeeded", "result": {}})

    target = make_target(UUID(payload["organization_id"]), max_request_bytes=64)
    executor = executor_for(payload, target, handler)
    result = await executor.execute(payload)

    assert result.status == "failed"
    assert result.error_code == "API_REQUEST_TOO_LARGE"
    assert calls == []


@pytest.mark.asyncio
async def test_api_executor_bounds_response_and_keeps_unknown_result_non_terminal():
    payload = make_payload()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b'{"status":"succeeded","result":{"payload":"' + b"x" * 100 + b'"}}',
        )

    target = make_target(UUID(payload["organization_id"]), max_response_bytes=64)
    executor = executor_for(payload, target, handler)
    result = await executor.execute(payload)

    assert result.status == "accepted"
    assert "reconciliation is required" in result.message


@pytest.mark.asyncio
async def test_api_executor_rejects_non_finite_json_response_as_ambiguous():
    payload = make_payload()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b'{"status":"succeeded","result":{"quantity":NaN}}',
        )

    executor = executor_for(payload, make_target(UUID(payload["organization_id"])), handler)
    result = await executor.execute(payload)

    assert result.status == "accepted"
    assert "reconciliation" in result.message


@pytest.mark.asyncio
async def test_api_target_reference_is_scoped_to_organization():
    payload = make_payload()
    other_organization = uuid4()
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"status": "succeeded", "result": {}})

    wrong_scope_key = (other_organization, "inventory-api-v1")
    executor = ApiFunctionExecutor(
        {wrong_scope_key: make_target(other_organization)},
        transport=httpx.MockTransport(handler),
        resolver=public_resolver,
    )
    result = await executor.execute(payload)

    assert result.status == "failed"
    assert result.error_code == "API_TARGET_NOT_REGISTERED"
    assert calls == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"url": "http://inventory.example.com/v1/execute"},
        {"url": "https://93.184.216.34/v1/execute", "allowed_hostname": "93.184.216.34"},
        {"url": "https://inventory.example.com.evil.test/v1/execute"},
        {"url": "https://user:pass@inventory.example.com/v1/execute"},
        {"url": "https://inventory.example.com/v1/../admin"},
        {"url": "https://inventory.example.com/v1/execute?next=https://evil.test"},
        {"auth_header_name": "Host"},
        {"auth_header_name": "Content-Length"},
        {"auth_secret": "secret\r\nInjected: yes"},
    ],
)
def test_api_target_rejects_unsafe_destination_or_credentials(overrides):
    with pytest.raises(ValueError):
        make_target(uuid4(), **overrides)


def test_api_executor_requires_explicit_target_catalog():
    with pytest.raises(ValueError, match="explicitly configured"):
        ApiFunctionExecutor({})
