from fastapi import FastAPI

from dang.app import create_app


EXPECTED_ROUTE_METHODS = {
    ("/health", "get"),
    ("/v1/agent/run", "post"),
    ("/v1/approvals", "get"),
    ("/v1/approvals/{approval_id}/decision", "post"),
    ("/v1/billing/plans", "get"),
    ("/v1/billing/usage", "post"),
    ("/v1/billing/subscriptions/{organization_id}", "get"),
    ("/v1/billing/google-play/account-binding/{organization_id}", "get"),
    ("/v1/billing/google-play/purchases", "post"),
    ("/v1/billing/google-play/notifications", "post"),
    ("/v1/billing/ledger/{organization_id}", "get"),
    ("/v1/privacy/account-deletion", "get"),
    ("/v1/privacy/account-deletion", "post"),
    ("/v1/knowledge/documents", "post"),
    ("/v1/knowledge/documents/{document_id}/ingest", "post"),
    ("/v1/knowledge/documents/{document_id}/status", "get"),
    ("/v1/knowledge/documents/{document_id}/queue", "post"),
    ("/v1/knowledge/search", "post"),
    ("/v1/operations/accept", "post"),
    ("/v1/operations/{operation_id}", "get"),
    ("/v1/operations/{operation_id}/resolve", "post"),
}

BEARER_PROTECTED_ROUTE_METHODS = EXPECTED_ROUTE_METHODS - {
    ("/health", "get"),
    # Google Play Pub/Sub uses OIDC audience/service-account verification,
    # not an end-user bearer token.
    ("/v1/billing/google-play/notifications", "post"),
}


def _openapi_operations(application: FastAPI) -> dict[tuple[str, str], dict]:
    schema = application.openapi()
    return {
        (path, method): operation
        for path, methods in schema["paths"].items()
        for method, operation in methods.items()
        if method in {"get", "post", "put", "patch", "delete"}
    }


def test_public_api_route_inventory_is_preserved():
    application = create_app(supabase_client=object())

    assert set(_openapi_operations(application)) == EXPECTED_ROUTE_METHODS


def test_end_user_api_routes_keep_bearer_authentication_contract():
    application = create_app(supabase_client=object())
    operations = _openapi_operations(application)

    for route_method in BEARER_PROTECTED_ROUTE_METHODS:
        operation = operations[route_method]
        assert any(
            "HTTPBearer" in requirement
            for requirement in operation.get("security", [])
        ), f"Bearer security missing from {route_method}"
