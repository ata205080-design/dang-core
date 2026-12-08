from fastapi import FastAPI
from starlette.requests import Request

from dang.api.v1.router import router as v1_router
from dang.api.v1.operations import router as operations_router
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
    assert runtime.identity_provider is app.state.identity_provider
    assert runtime.billing_service is app.state.billing_service
    assert get_identity_provider(request) is runtime.identity_provider
    assert get_billing_service(request) is runtime.billing_service
    assert get_agent_core(request) is runtime.agent_core


def test_internal_worker_routes_remain_registered_but_hidden_from_openapi():
    app = create_app(supabase_client=object())
    openapi_paths = _paths(app)
    recovery_route_methods = {
        (route.path, method)
        for route in app.routes
        if hasattr(route, "path")
        for method in (getattr(route, "methods", None) or set())
    }
    operation_app = FastAPI()
    operation_app.include_router(operations_router)
    operation_app.openapi()
    operation_route_methods = {
        (route.path, method)
        for route in operation_app.routes
        if hasattr(route, "path")
        for method in (getattr(route, "methods", None) or set())
    }

    assert ("/internal/recovery/run-batch", "POST") in recovery_route_methods
    assert ("/internal/operations/run-batch", "POST") in operation_route_methods
    assert "/internal/recovery/run-batch" not in openapi_paths
    assert "/internal/operations/run-batch" not in openapi_paths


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
