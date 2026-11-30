from fastapi.testclient import TestClient

from dang.app import create_app


def test_v1_aggregator_preserves_existing_endpoint_paths() -> None:
    app = create_app(supabase_client=object())
    paths = {route.path for route in app.routes}

    assert "/v1/audio/transcriptions" in paths
    assert "/v1/knowledge/documents" in paths
    assert "/v1/billing/subscriptions/{organization_id}" in paths
    assert "/v1/models/catalog" in paths
    assert "/v1/privacy/account-deletion" in paths
    assert "/v1/approvals" in paths
    assert "/v1/agent/run" in paths
    assert "/v1/operations/accept" in paths
    assert "/v1/operations/{operation_id}" in paths
    assert "/v1/operations/{operation_id}/resolve" in paths
    assert "/internal/operations/run-batch" in paths
    assert "/internal/recovery/run-batch" in paths
    assert "/health" in paths


def test_health_route_reports_liveness_without_exposing_runtime_details() -> None:
    client = TestClient(create_app(supabase_client=object()))

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "dang-core-api"}



def test_application_has_no_duplicate_http_method_and_path_pairs() -> None:
    app = create_app(supabase_client=object())
    registered = [
        (route.path, method)
        for route in app.routes
        if hasattr(route, "methods")
        for method in route.methods
    ]

    assert len(registered) == len(set(registered))


def test_router_factory_does_not_mutate_global_routes_between_app_instances() -> None:
    first = create_app(supabase_client=object())
    second = create_app(supabase_client=object())

    first_routes = {
        (route.path, tuple(sorted(route.methods)))
        for route in first.routes
        if hasattr(route, "methods")
    }
    second_routes = {
        (route.path, tuple(sorted(route.methods)))
        for route in second.routes
        if hasattr(route, "methods")
    }

    assert first_routes == second_routes
    assert len(first_routes) == len(
        [
            (route.path, tuple(sorted(route.methods)))
            for route in first.routes
            if hasattr(route, "methods")
        ]
    )
