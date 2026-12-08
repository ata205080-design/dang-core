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
    assert runtime.identity_provider is app.state.identity_provider
    assert runtime.billing_service is app.state.billing_service
    assert get_identity_provider(request) is runtime.identity_provider
    assert get_billing_service(request) is runtime.billing_service
    assert get_agent_core(request) is runtime.agent_core
