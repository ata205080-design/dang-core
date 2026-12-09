from dataclasses import dataclass

import httpx
import pytest
from fastapi import FastAPI
from starlette.requests import Request

from dang.api.v1.router import router as v1_router
from dang.app import create_app
from dang.core.dependencies import (
    get_agent_core,
    get_billing_service,
    get_identity_provider,
    get_runtime,
)


def _paths(application: FastAPI) -> set[str]:
    return set(application.openapi()["paths"])


def test_v1_router_preserves_existing_domain_route_prefixes():
    application = FastAPI()
    application.include_router(v1_router)
    paths = _paths(application)

    assert any(path.startswith("/v1/approvals") for path in paths)
    assert any(path.startswith("/v1/billing") for path in paths)
    assert any(path.startswith("/v1/privacy") for path in paths)
    assert any(path.startswith("/v1/knowledge") for path in paths)


def test_application_keeps_legacy_and_versioned_routes_available():
    app = create_app(supabase_client=object())
    paths = _paths(app)

    assert "/v1/agent/run" in paths
    assert "/v1/operations/accept" in paths
    assert "/health" in paths
    assert any(path.startswith("/v1/approvals") for path in paths)
    assert any(path.startswith("/v1/billing") for path in paths)
    assert any(path.startswith("/v1/privacy") for path in paths)
    assert any(path.startswith("/v1/knowledge") for path in paths)


def test_fastapi_routers_share_one_application_runtime_graph():
    app = create_app(supabase_client=object())
    request = Request({"type": "http", "app": app})
    runtime = get_runtime(request)

    assert app.state.runtime is runtime
    assert runtime.supabase_rest is app.state.supabase_rest
    assert runtime.audit_writer is app.state.audit_writer
    assert runtime.identity_provider is app.state.identity_provider
    assert runtime.billing_service is app.state.billing_service
    assert get_identity_provider(request) is runtime.identity_provider
    assert get_billing_service(request) is runtime.billing_service
    assert get_agent_core(request) is runtime.agent_core


@pytest.mark.asyncio
async def test_internal_worker_route_is_callable_but_hidden_from_openapi(monkeypatch):
    @dataclass
    class WorkerReport:
        processed: int

    class WorkerFake:
        async def run_once(self, *, limit):
            return WorkerReport(processed=limit)

    class AgentCoreStub:
        _operation_worker = WorkerFake()
        _operation_ledger = object()

    worker_key = "w" * 40
    monkeypatch.setenv("DANG_OPERATION_WORKER_WEBHOOK_KEY", worker_key)
    app = create_app(supabase_client=object(), agent_core=AgentCoreStub())

    assert "/internal/operations/run-batch" not in app.openapi()["paths"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        unauthorized = await client.post("/internal/operations/run-batch")
        accepted = await client.post(
            "/internal/operations/run-batch",
            headers={"X-DANG-Operation-Worker-Key": worker_key},
            params={"limit": 7},
        )

    assert unauthorized.status_code == 401
    assert accepted.status_code == 200
    assert accepted.json() == {"processed": 7}


def test_public_api_route_method_contracts_are_preserved():
    app = create_app(supabase_client=object())
    route_methods = {
        (path, method.upper())
        for path, path_item in app.openapi()["paths"].items()
        for method in path_item
    }

    expected = {
        ("/health", "GET"),
        ("/v1/agent/run", "POST"),
        ("/v1/operations/accept", "POST"),
        ("/v1/operations/{operation_id}", "GET"),
        ("/v1/operations/{operation_id}/resolve", "POST"),
        ("/v1/approvals", "GET"),
        ("/v1/approvals/{approval_id}/decision", "POST"),
        ("/v1/billing/plans", "GET"),
        ("/v1/billing/usage", "POST"),
        ("/v1/knowledge/search", "POST"),
        ("/v1/privacy/account-deletion", "POST"),
        ("/v1/privacy/account-deletion", "GET"),
        ("/v1/billing/google-play/notifications", "POST"),
    }
    assert expected <= route_methods


@pytest.mark.asyncio
async def test_internal_recovery_route_is_callable_but_hidden_from_openapi():
    @dataclass
    class RecoveryReport:
        completed: int

    class RecoveryRunnerFake:
        async def run_batch(self):
            return RecoveryReport(completed=3)

    recovery_key = "r" * 40
    app = create_app(
        supabase_client=object(),
        recovery_batch_runner=RecoveryRunnerFake(),
        recovery_webhook_key=recovery_key,
    )

    assert "/internal/recovery/run-batch" not in app.openapi()["paths"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        unauthorized = await client.post("/internal/recovery/run-batch")
        accepted = await client.post(
            "/internal/recovery/run-batch",
            headers={"X-Dang-Recovery-Key": recovery_key},
        )

    assert unauthorized.status_code == 401
    assert accepted.status_code == 200
    assert accepted.json() == {"completed": 3}
