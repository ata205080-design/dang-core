from dang.api.v1.router import router as v1_router
from dang.app import create_app


def test_v1_router_preserves_existing_domain_route_prefixes():
    paths = {route.path for route in v1_router.routes}

    assert any(path.startswith("/v1/approvals") for path in paths)
    assert any(path.startswith("/v1/billing") for path in paths)
    assert any(path.startswith("/v1/privacy") for path in paths)
    assert any(path.startswith("/v1/knowledge") for path in paths)


def test_application_keeps_legacy_and_versioned_routes_available():
    app = create_app(supabase_client=object())
    paths = {route.path for route in app.routes}

    assert "/v1/agent/run" in paths
    assert "/v1/operations/accept" in paths
    assert "/health" in paths
    assert any(path.startswith("/v1/approvals") for path in paths)
    assert any(path.startswith("/v1/billing") for path in paths)
    assert any(path.startswith("/v1/privacy") for path in paths)
    assert any(path.startswith("/v1/knowledge") for path in paths)
