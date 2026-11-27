from uuid import uuid4

import httpx
import pytest

from dang.app import create_app
from dang.billing.service import BillingService
from dang.integrations.supabase_identity import (
    AuthenticatedOrganizationUser,
    IdentityAuthorizationError,
)


class IdentityFake:
    def __init__(self, organization_id, error=None):
        self.organization_id = organization_id
        self.error = error
        self.calls = []

    async def authenticate(self, *, access_token, organization_id):
        self.calls.append((access_token, organization_id))
        if self.error:
            raise self.error
        return AuthenticatedOrganizationUser(
            user_id=uuid4(), organization_id=self.organization_id, role="manager"
        )


class SupabaseRpcFake:
    def __init__(self, result=None, error=None):
        self.result = result or [{
            "usage_record_id": str(uuid4()),
            "ledger_entry_id": str(uuid4()),
            "amount_minor": 125,
            "currency": "EUR",
            "was_replayed": False,
        }]
        self.error = error
        self.calls = []

    async def rpc(self, function_name, payload, *, access_token=None):
        self.calls.append((function_name, payload, access_token))
        if self.error:
            raise self.error
        return self.result


def make_app(organization_id, *, identity_error=None, rpc_result=None, rpc_error=None):
    identity = IdentityFake(organization_id, error=identity_error)
    db = SupabaseRpcFake(result=rpc_result, error=rpc_error)
    app = create_app(supabase_client=db, identity_provider=identity)
    app.state.billing_service = BillingService(db)
    return app, identity, db


@pytest.mark.asyncio
async def test_billing_usage_endpoint_uses_verified_tenant_and_server_price():
    organization_id = uuid4()
    app, identity, db = make_app(organization_id)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/billing/usage",
            headers={"Authorization": "Bearer user-token"},
            json={
                "organization_id": str(organization_id),
                "idempotency_key": "usage-001",
                "category": "model_input",
                "quantity": "2.5",
                "unit": "1k_tokens",
                "provider": "gemini",
                "model": "gemini-flash",
                "metadata": {"trace": "abc"},
            },
        )
    assert response.status_code == 201
    assert response.json()["amount_minor"] == 125
    assert identity.calls == [("user-token", organization_id)]
    name, payload, token = db.calls[0]
    assert name == "record_billing_usage"
    assert payload["p_organization_id"] == str(organization_id)
    assert payload["p_quantity"] == "2.5"
    assert "p_unit_price_minor" not in payload
    assert token == "user-token"


@pytest.mark.asyncio
async def test_billing_usage_endpoint_rejects_non_member_before_rpc():
    organization_id = uuid4()
    app, _, db = make_app(
        organization_id, identity_error=IdentityAuthorizationError("not a member")
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/billing/usage",
            headers={"Authorization": "Bearer user-token"},
            json={
                "organization_id": str(uuid4()),
                "idempotency_key": "usage-002",
                "category": "compute",
                "quantity": "1",
                "unit": "second",
            },
        )
    assert response.status_code == 403
    assert db.calls == []


@pytest.mark.asyncio
async def test_billing_usage_endpoint_rejects_client_supplied_price_fields():
    organization_id = uuid4()
    app, _, db = make_app(organization_id)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/billing/usage",
            headers={"Authorization": "Bearer user-token"},
            json={
                "organization_id": str(organization_id),
                "idempotency_key": "usage-003",
                "category": "compute",
                "quantity": "1",
                "unit": "second",
                "unit_price_minor": 1,
                "currency": "EUR",
            },
        )
    assert response.status_code == 422
    assert db.calls == []
