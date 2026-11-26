from uuid import uuid4

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.approval_api import router


def test_approval_router_forwards_user_token_to_database_authorization():
    observed = []

    def handler(request):
        observed.append(request)
        return httpx.Response(
            200,
            json={"outcome": "rejected", "approval_id": str(uuid4())},
        )

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
        transport=httpx.MockTransport(handler),
    )
    app = FastAPI()
    app.state.supabase_rest = client
    app.include_router(router)

    response = TestClient(app).post(
        f"/v1/approvals/{uuid4()}/decision",
        headers={"Authorization": "Bearer user-access-token"},
        json={"decision": "rejected", "reason": "Not authorized"},
    )

    assert response.status_code == 200
    assert response.json()["outcome"] == "rejected"
    assert len(observed) == 1
    assert observed[0].headers["apikey"] == "service-secret"
    assert observed[0].headers["authorization"] == "Bearer user-access-token"
    assert observed[0].url.path.endswith("/rpc/decide_approval_request")
    assert observed[0].read()


def test_approval_router_requires_bearer_token():
    app = FastAPI()
    app.include_router(router)
    response = TestClient(app).post(
        f"/v1/approvals/{uuid4()}/decision",
        json={"decision": "approved"},
    )
    assert response.status_code == 401


def test_approval_router_rejects_extra_request_fields():
    app = FastAPI()
    app.include_router(router)
    response = TestClient(app).post(
        f"/v1/approvals/{uuid4()}/decision",
        headers={"Authorization": "Bearer user-access-token"},
        json={"decision": "approved", "organization_id": str(uuid4())},
    )
    assert response.status_code == 422
