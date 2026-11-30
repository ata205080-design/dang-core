from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from dang.app import create_app
from dang.integrations.supabase_identity import (
    AuthenticatedOrganizationUser,
    IdentityAuthorizationError,
)


class ResolutionIdentityFake:
    def __init__(self, *, role="manager", reject=False):
        self.role = role
        self.reject = reject
        self.user_id = uuid4()

    async def authenticate(self, *, access_token, organization_id):
        if self.reject:
            raise IdentityAuthorizationError("membership inactive")
        return AuthenticatedOrganizationUser(
            user_id=self.user_id,
            organization_id=organization_id,
            role=self.role,
        )


class OperationLedgerFake:
    def __init__(self, *, resolved=True, error=None):
        self.resolved = resolved
        self.error = error
        self.calls = []

    async def resolve_unknown_operation(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.resolved


def make_client(*, role="manager", resolved=True, reject=False, error=None):
    ledger = OperationLedgerFake(resolved=resolved, error=error)
    identity = ResolutionIdentityFake(role=role, reject=reject)
    agent = SimpleNamespace(_operation_ledger=ledger, _operation_worker=None)
    client = TestClient(
        create_app(
            supabase_client=object(),
            agent_core=agent,
            identity_provider=identity,
        )
    )
    return client, ledger, identity


def request_body(organization_id):
    return {
        "organization_id": str(organization_id),
        "resolution": "succeeded",
        "reason": "Verified against the external inventory system",
        "result": {"updated": 3},
    }


def test_manager_can_resolve_unknown_operation_with_verified_identity():
    organization_id, operation_id = uuid4(), uuid4()
    client, ledger, identity = make_client()

    response = client.post(
        f"/v1/operations/{operation_id}/resolve",
        headers={"Authorization": "Bearer verified-manager-token"},
        json=request_body(organization_id),
    )

    assert response.status_code == 200
    assert response.json() == {
        "operation_id": str(operation_id),
        "status": "succeeded",
        "resolved": True,
    }
    assert ledger.calls == [{
        "organization_id": organization_id,
        "operation_id": operation_id,
        "resolver_user_id": identity.user_id,
        "resolution": "succeeded",
        "reason": "Verified against the external inventory system",
        "result": {"updated": 3},
    }]


def test_operator_cannot_resolve_unknown_operation():
    organization_id, operation_id = uuid4(), uuid4()
    client, ledger, _ = make_client(role="operator")

    response = client.post(
        f"/v1/operations/{operation_id}/resolve",
        headers={"Authorization": "Bearer verified-operator-token"},
        json=request_body(organization_id),
    )

    assert response.status_code == 403
    assert ledger.calls == []


def test_inactive_membership_cannot_resolve_unknown_operation():
    organization_id, operation_id = uuid4(), uuid4()
    client, ledger, _ = make_client(reject=True)

    response = client.post(
        f"/v1/operations/{operation_id}/resolve",
        headers={"Authorization": "Bearer inactive-token"},
        json=request_body(organization_id),
    )

    assert response.status_code == 403
    assert ledger.calls == []


def test_operation_resolution_returns_conflict_when_operation_is_not_unknown():
    organization_id, operation_id = uuid4(), uuid4()
    client, ledger, _ = make_client(resolved=False)

    response = client.post(
        f"/v1/operations/{operation_id}/resolve",
        headers={"Authorization": "Bearer verified-manager-token"},
        json=request_body(organization_id),
    )

    assert response.status_code == 409
    assert len(ledger.calls) == 1


def test_operation_resolution_requires_bearer_authentication():
    organization_id, operation_id = uuid4(), uuid4()
    client, ledger, _ = make_client()

    response = client.post(
        f"/v1/operations/{operation_id}/resolve",
        json=request_body(organization_id),
    )

    assert response.status_code == 401
    assert ledger.calls == []


@pytest.mark.parametrize(
    ("database_status", "expected_status"),
    [(400, 422), (403, 403), (409, 409)],
)
def test_operation_resolution_maps_database_rejections_to_client_status(
    database_status,
    expected_status,
):
    organization_id, operation_id = uuid4(), uuid4()
    response = httpx.Response(
        database_status,
        request=httpx.Request(
            "POST",
            "https://project.supabase.co/rest/v1/rpc/resolve_unknown_agent_operation",
        ),
    )
    error = httpx.HTTPStatusError(
        "database rejected operation resolution",
        request=response.request,
        response=response,
    )
    client, ledger, _ = make_client(error=error)

    result = client.post(
        f"/v1/operations/{operation_id}/resolve",
        headers={"Authorization": "Bearer verified-manager-token"},
        json=request_body(organization_id),
    )

    assert result.status_code == expected_status
    assert len(ledger.calls) == 1
