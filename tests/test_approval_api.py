from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from dang.app import create_app
from dang.integrations.supabase_rest import SupabaseRestClient


def build_client(handler=None):
    transport = httpx.MockTransport(handler) if handler else None
    return SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
        transport=transport,
    )


def test_approval_inbox_forwards_user_token_and_pagination():
    observed = []

    def handler(request):
        observed.append(request)
        return httpx.Response(
            200,
            json={"items": [{"approval_id": str(uuid4()), "status": "pending"}],
                  "total": 1, "limit": 10, "offset": 5},
        )

    response = TestClient(create_app(build_client(handler))).get(
        "/v1/approvals?limit=10&offset=5",
        headers={"Authorization": "Bearer manager-access-token"},
    )

    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert len(observed) == 1
    assert observed[0].headers["apikey"] == "service-secret"
    assert observed[0].headers["authorization"] == "Bearer manager-access-token"
    assert observed[0].url.path.endswith("/rpc/list_pending_approval_requests")
    assert observed[0].read() == b'{"p_limit":10,"p_offset":5}'


def test_approval_inbox_requires_authentication():
    response = TestClient(create_app(build_client())).get("/v1/approvals")
    assert response.status_code == 401


def test_approval_inbox_enforces_page_size_limit():
    response = TestClient(create_app(build_client())).get(
        "/v1/approvals?limit=101",
        headers={"Authorization": "Bearer manager-access-token"},
    )
    assert response.status_code == 422


def test_approval_decision_requires_bearer_token():
    response = TestClient(create_app(build_client())).post(
        f"/v1/approvals/{uuid4()}/decision",
        json={"decision": "approved"},
    )
    assert response.status_code == 401
