from uuid import uuid4

from fastapi.testclient import TestClient

from dang.app import create_app
from dang.integrations.supabase_identity import AuthenticatedOrganizationUser
from dang.tools.contracts import ExecutionStatus, ToolExecutionResult


class OperationAcceptIdentityFake:
    async def authenticate(self, *, access_token, organization_id):
        return AuthenticatedOrganizationUser(
            user_id=uuid4(),
            organization_id=organization_id,
            role="operator",
        )


class AwaitingApprovalAgentFake:
    def __init__(self, result):
        self._operation_ledger = object()
        self.result = result
        self.calls = []

    async def accept_operation(self, *, request, context):
        self.calls.append((request, context))
        return self.result


def test_operation_accept_endpoint_returns_202_and_approval_id():
    organization_id = uuid4()
    approval_id = uuid4()
    agent = AwaitingApprovalAgentFake(
        ToolExecutionResult(
            request_id=uuid4(),
            status=ExecutionStatus.AWAITING_APPROVAL,
            approval_id=approval_id,
            error_code="APPROVAL_REQUIRED",
        )
    )
    client = TestClient(
        create_app(
            supabase_client=object(),
            agent_core=agent,
            identity_provider=OperationAcceptIdentityFake(),
        )
    )

    response = client.post(
        "/v1/operations/accept",
        headers={"Authorization": "Bearer verified-user-token"},
        json={
            "organization_id": str(organization_id),
            "request": {
                "tool_id": "inventory.adjust",
                "tool_version": "1.0.0",
                "arguments": {"sku": "SKU-100", "quantity": 2},
                "idempotency_key": "inventory-adjust-approval-0001",
            },
        },
    )

    assert response.status_code == 202
    assert response.json()["status"] == "awaiting_approval"
    assert response.json()["approval_id"] == str(approval_id)
    assert response.json()["operation_id"] is None
    assert len(agent.calls) == 1
    _, trusted_context = agent.calls[0]
    assert trusted_context.organization_id == organization_id
    assert trusted_context.user_id is not None
    assert trusted_context.role == "operator"


import pytest

from dang.integrations.supabase_identity import (
    IdentityAuthenticationError,
    IdentityAuthorizationError,
    IdentityProviderUnavailableError,
)


class FailingOperationAcceptIdentityFake:
    def __init__(self, error):
        self.error = error

    async def authenticate(self, *, access_token, organization_id):
        raise self.error


@pytest.mark.parametrize(
    ("identity_error", "expected_status"),
    [
        (IdentityAuthenticationError("expired"), 401),
        (IdentityAuthorizationError("membership inactive"), 403),
        (IdentityProviderUnavailableError("auth unavailable"), 502),
    ],
)
def test_operation_accept_endpoint_maps_identity_failures(
    identity_error,
    expected_status,
):
    agent = AwaitingApprovalAgentFake(
        ToolExecutionResult(
            request_id=uuid4(),
            status=ExecutionStatus.ACCEPTED,
        )
    )
    client = TestClient(
        create_app(
            supabase_client=object(),
            agent_core=agent,
            identity_provider=FailingOperationAcceptIdentityFake(identity_error),
        )
    )

    response = client.post(
        "/v1/operations/accept",
        headers={"Authorization": "Bearer supplied-token"},
        json={
            "organization_id": str(uuid4()),
            "request": {
                "tool_id": "inventory.adjust",
                "tool_version": "1.0.0",
                "arguments": {"sku": "SKU-100", "quantity": 2},
                "idempotency_key": "inventory-adjust-auth-failure-01",
            },
        },
    )

    assert response.status_code == expected_status
    assert agent.calls == []
