import json

import httpx
import pytest

from dang.tools.adapters.n8n_observer import N8nExecutionObserver


def observer(handler):
    transport = httpx.MockTransport(handler)
    return N8nExecutionObserver(
        base_url="https://n8n.example.test",
        api_key="test-api-key-not-a-real-secret",
        transport=transport,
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
                "data": {"resultData": {"runData": {"HTTP Request": [{"data": {"main": [[{"json": {"ok": True}}]}}}]}}},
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
            json={"id": "exec-999", "workflowId": "wf-1", "status": "success"},
        )

    with pytest.raises(ValueError, match="different execution"):
        await observer(handle).get_execution_state(
            workflow_id="wf-1",
            execution_id="exec-42",
        )


@pytest.mark.parametrize(
    "base_url",
    [
        "http://n8n.example.test",
        "https://user:pass@n8n.example.test",
        "https://n8n.example.test?next=https://attacker.example",
        "https://n8n.example.test#fragment",
        "https://n8n.example.test:invalid",
        "https:///missing-host",
        "https://n8n.example.test/path with spaces",
    ],
)
def test_observer_rejects_unsafe_or_malformed_api_base_urls(base_url):
    with pytest.raises(ValueError):
        N8nExecutionObserver(base_url=base_url, api_key="test-api-key")


@pytest.mark.parametrize("api_key", ["", "   ", "key\nforged: value", "key\rforged: value"])
def test_observer_rejects_blank_or_multiline_api_keys(api_key):
    with pytest.raises(ValueError):
        N8nExecutionObserver(base_url="https://n8n.example.test", api_key=api_key)



@pytest.mark.asyncio
@pytest.mark.parametrize(
    "run_data",
    [
        {"HTTP Request": "not-a-run-list"},
        {"HTTP Request": [{}]},
        {"HTTP Request": [{"data": {}}]},
        {},
    ],
)
async def test_observer_rejects_malformed_or_empty_node_run_evidence(run_data):
    def handle(request):
        return httpx.Response(
            200,
            json={
                "id": "exec-42",
                "workflowId": "wf-1",
                "status": "success",
                "data": {"resultData": {"runData": run_data}},
            },
        )

    state = await observer(handle).get_execution_state(
        workflow_id="wf-1",
        execution_id="exec-42",
    )

    assert state.status == "success"
    assert state.result_available is False
    assert state.evidence_reference is None
