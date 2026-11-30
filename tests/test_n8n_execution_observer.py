import json
import socket

import httpx
import pytest

from dang.tools.adapters.n8n_observer import N8nExecutionObserver


def public_resolver(host, port, family, socktype):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


def private_resolver(host, port, family, socktype):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]


def observer(handler):
    transport = httpx.MockTransport(handler)
    return N8nExecutionObserver(
        base_url="https://n8n.example.test",
        api_key="test-api-key-not-a-real-secret",
        transport=transport,
        resolver=public_resolver,
    )


@pytest.mark.asyncio
async def test_observer_reads_execution_and_returns_evidence_reference():
    def handle(request):
        assert request.method == "GET"
        assert request.url.path == "/api/v1/executions/exec-42"
        assert request.url.params["includeData"] == "true"
        assert request.headers["X-N8N-API-KEY"] == "test-api-key-not-a-real-secret"
        return httpx.Response(
            200,
            json={
                "id": "exec-42",
                "workflowId": "wf-1",
                "status": "success",
                "data": {"resultData": {"runData": {"HTTP Request": [{"data": {}}]}}},
            },
        )

    state = await observer(handle).get_execution_state(
        workflow_id="wf-1",
        execution_id="exec-42",
    )

    assert state.status == "success"
    assert state.result_available is True
    assert state.evidence_reference == "n8n://wf-1/executions/exec-42"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["new", "running", "waiting", "error", "crashed", "canceled"])
async def test_observer_maps_known_non_success_status_without_evidence(status):
    def handle(request):
        return httpx.Response(
            200,
            json={"id": "exec-42", "workflowId": "wf-1", "status": status},
        )

    state = await observer(handle).get_execution_state(
        workflow_id="wf-1",
        execution_id="exec-42",
    )

    assert state.status == status
    assert state.result_available is False
    assert state.evidence_reference is None


@pytest.mark.asyncio
async def test_observer_rejects_workflow_mismatch():
    def handle(request):
        return httpx.Response(
            200,
            json={"id": "exec-42", "workflowId": "another-workflow", "status": "success"},
        )

    with pytest.raises(ValueError, match="different workflow"):
        await observer(handle).get_execution_state(
            workflow_id="wf-1",
            execution_id="exec-42",
        )


@pytest.mark.asyncio
async def test_observer_rejects_non_object_payload():
    def handle(request):
        return httpx.Response(200, content=json.dumps(["invalid"]).encode())

    with pytest.raises(TypeError, match="must be an object"):
        await observer(handle).get_execution_state(
            workflow_id="wf-1",
            execution_id="exec-42",
        )


@pytest.mark.asyncio
async def test_observer_does_not_mark_success_without_node_run_data_as_evidence():
    def handle(request):
        return httpx.Response(
            200,
            json={"id": "exec-42", "workflowId": "wf-1", "status": "success", "data": {}},
        )

    state = await observer(handle).get_execution_state(
        workflow_id="wf-1",
        execution_id="exec-42",
    )

    assert state.status == "success"
    assert state.result_available is False
    assert state.evidence_reference is None


def test_observer_requires_https_api_url():
    with pytest.raises(ValueError, match="HTTPS"):
        N8nExecutionObserver(
            base_url="http://n8n.example.test",
            api_key="test-api-key",
        )


@pytest.mark.asyncio
async def test_observer_rejects_execution_id_mismatch():
    def handle(request):
        return httpx.Response(
            200,
            json={
                "id": "different-execution",
                "workflowId": "wf-1",
                "status": "success",
                "data": {"resultData": {"runData": {"HTTP Request": [{"data": {}}]}}},
            },
        )

    with pytest.raises(ValueError, match="different execution"):
        await observer(handle).get_execution_state(
            workflow_id="wf-1",
            execution_id="exec-42",
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [None, True, [], {}])
async def test_observer_maps_malformed_status_to_unknown(status):
    def handle(request):
        return httpx.Response(
            200,
            json={"id": "exec-42", "workflowId": "wf-1", "status": status},
        )

    state = await observer(handle).get_execution_state(
        workflow_id="wf-1",
        execution_id="exec-42",
    )

    assert state.status == "unknown"
    assert state.result_available is False
    assert state.evidence_reference is None


@pytest.mark.asyncio
async def test_observer_rejects_non_string_execution_id_even_when_stringifies_equal():
    def handle(request):
        return httpx.Response(
            200,
            json={
                "id": 42,
                "workflowId": "wf-1",
                "status": "success",
                "data": {"resultData": {"runData": {"HTTP Request": [{"data": {}}]}}},
            },
        )

    with pytest.raises(ValueError, match="different execution"):
        await observer(handle).get_execution_state(
            workflow_id="wf-1",
            execution_id="42",
        )


@pytest.mark.asyncio
async def test_observer_bounds_execution_response_size():
    def handle(request):
        return httpx.Response(
            200,
            content=(
                b'{"id":"exec-42","workflowId":"wf-1","status":"success","data":"'
                + b"x" * 100
                + b'"}'
            ),
        )

    limited = N8nExecutionObserver(
        base_url="https://n8n.example.test",
        api_key="test-api-key-not-a-real-secret",
        max_response_bytes=64,
        transport=httpx.MockTransport(handle),
        resolver=public_resolver,
    )
    with pytest.raises(ValueError, match="exceeds configured limit"):
        await limited.get_execution_state(
            workflow_id="wf-1",
            execution_id="exec-42",
        )


@pytest.mark.asyncio
async def test_observer_does_not_follow_redirects():
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(
            307,
            headers={"Location": "https://other.example/collect"},
        )

    with pytest.raises(httpx.HTTPStatusError):
        await observer(handle).get_execution_state(
            workflow_id="wf-1",
            execution_id="exec-42",
        )
    assert len(calls) == 1


@pytest.mark.parametrize(
    "base_url",
    [
        "http://n8n.example.test",
        "https://user:pass@n8n.example.test",
        "https://n8n.example.test?token=secret",
        "https://n8n.example.test/api/../admin",
        "https://n8n.example.test/api/%2e%2e/admin",
    ],
)
def test_observer_rejects_unsafe_base_urls(base_url):
    with pytest.raises(ValueError):
        N8nExecutionObserver(
            base_url=base_url,
            api_key="test-api-key-not-a-real-secret",
        )


def test_observer_rejects_api_key_with_newlines():
    with pytest.raises(ValueError, match="API key is invalid"):
        N8nExecutionObserver(
            base_url="https://n8n.example.test",
            api_key="test-api-key-not-a-real-secret\rInjected: yes",
        )


def test_observer_requires_minimum_api_key_length():
    with pytest.raises(ValueError, match="API key is invalid"):
        N8nExecutionObserver(
            base_url="https://n8n.example.test",
            api_key="too-short",
        )



@pytest.mark.asyncio
async def test_observer_rejects_private_dns_before_network_request():
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(200, json={"id": "exec-42", "workflowId": "wf-1", "status": "success"})

    guarded = N8nExecutionObserver(
        base_url="https://n8n.example.test",
        api_key="test-api-key-not-a-real-secret",
        transport=httpx.MockTransport(handle),
        resolver=private_resolver,
    )
    with pytest.raises(ValueError, match="non-public IP"):
        await guarded.get_execution_state(workflow_id="wf-1", execution_id="exec-42")
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("workflow_id,execution_id", [(None, "exec-42"), ("wf-1", None), (" ", "exec-42"), ("wf-1", "x" * 257)])
async def test_observer_rejects_invalid_or_unbounded_identifiers(workflow_id, execution_id):
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(200, json={"id": "exec-42", "workflowId": "wf-1", "status": "success"})

    guarded = N8nExecutionObserver(
        base_url="https://n8n.example.test",
        api_key="test-api-key-not-a-real-secret",
        transport=httpx.MockTransport(handle),
        resolver=public_resolver,
    )
    with pytest.raises(ValueError, match="valid bounded strings"):
        await guarded.get_execution_state(workflow_id=workflow_id, execution_id=execution_id)
    assert calls == []
