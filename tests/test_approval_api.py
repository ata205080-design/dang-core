from types import SimpleNamespace
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from dang.app import create_app
from dang.integrations.supabase_identity import (
    AuthenticatedOrganizationUser,
    IdentityAuthorizationError,
)
from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.contracts import ExecutionStatus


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


class ApprovalIdentityFake:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    async def authenticate(self, *, access_token, organization_id):
        self.calls.append((access_token, organization_id))
        if self.error:
            raise self.error
        return self.result


class ApprovalContinuationCoreFake:
    def __init__(self):
        self.calls = []

    async def resume_approved(self, *, approval_id, context):
        self.calls.append((approval_id, context))
        return SimpleNamespace(
            status=ExecutionStatus.SUCCEEDED,
            request_id=uuid4(),
            workflow_execution_id="n8n-exec-123",
            error_code=None,
            message=None,
        )


def test_approval_continuation_requires_authenticated_active_membership():
    organization_id, user_id, approval_id = uuid4(), uuid4(), uuid4()
    identity = ApprovalIdentityFake(
        AuthenticatedOrganizationUser(
            user_id=user_id,
            organization_id=organization_id,
            role="manager",
        )
    )
    core = ApprovalContinuationCoreFake()
    response = TestClient(
        create_app(
            build_client(),
            identity_provider=identity,
            agent_core=core,
        )
    ).post(
        f"/v1/approvals/{approval_id}/continue",
        headers={"Authorization": "Bearer requester-token"},
        json={"organization_id": str(organization_id)},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "succeeded"
    assert response.json()["workflow_execution_id"] == "n8n-exec-123"
    assert identity.calls == [("requester-token", organization_id)]
    assert core.calls[0][0] == approval_id
    assert core.calls[0][1].user_id == user_id
    assert core.calls[0][1].organization_id == organization_id


def test_approval_continuation_rejects_nonmember_before_core_execution():
    identity = ApprovalIdentityFake(error=IdentityAuthorizationError("not a member"))
    core = ApprovalContinuationCoreFake()
    organization_id = uuid4()
    response = TestClient(
        create_app(
            build_client(),
            identity_provider=identity,
            agent_core=core,
        )
    ).post(
        f"/v1/approvals/{uuid4()}/continue",
        headers={"Authorization": "Bearer outsider-token"},
        json={"organization_id": str(organization_id)},
    )
    assert response.status_code == 403
    assert core.calls == []


def test_approval_continuation_rejects_identity_provider_organization_mismatch():
    requested_organization_id, returned_organization_id = uuid4(), uuid4()
    identity = ApprovalIdentityFake(
        AuthenticatedOrganizationUser(
            user_id=uuid4(),
            organization_id=returned_organization_id,
            role="manager",
        )
    )
    core = ApprovalContinuationCoreFake()
    response = TestClient(
        create_app(
            build_client(),
            identity_provider=identity,
            agent_core=core,
        )
    ).post(
        f"/v1/approvals/{uuid4()}/continue",
        headers={"Authorization": "Bearer verified-token"},
        json={"organization_id": str(requested_organization_id)},
    )

    assert response.status_code == 403
    assert identity.calls == [("verified-token", requested_organization_id)]
    assert core.calls == []
\n