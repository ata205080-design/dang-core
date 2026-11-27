from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest

from dang.app import create_app
from dang.billing.contracts import SubscriptionStatus, VerifiedProviderEvent
from dang.billing.google_play_service import GooglePlaySubscriptionService
from dang.billing.service import BillingService
from dang.integrations.supabase_identity import (
    AuthenticatedOrganizationUser,
    IdentityAuthorizationError,
)


class IdentityFake:
    def __init__(self, organization_id, role="manager", error=None):
        self.organization_id = organization_id
        self.role = role
        self.error = error
        self.calls = []

    async def authenticate(self, *, access_token, organization_id):
        self.calls.append((access_token, organization_id))
        if self.error:
            raise self.error
        return AuthenticatedOrganizationUser(
            user_id=uuid4(), organization_id=self.organization_id, role=self.role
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
        self.read_calls = []
        self.read_result = []

    async def rpc(self, function_name, payload, *, access_token=None):
        self.calls.append((function_name, payload, access_token))
        if self.error:
            raise self.error
        return self.result

    async def select_many(self, table, params, *, max_rows=100, access_token=None):
        self.read_calls.append((table, params, max_rows, access_token))
        return self.read_result


class PlayVerifierFake:
    def __init__(self, organization_id):
        self.organization_id = organization_id
        self.calls = []

    async def verify_subscription(self, **kwargs):
        self.calls.append(kwargs)
        return VerifiedProviderEvent(
            provider="google_play",
            event_id="purchase-event:test-digest",
            event_type="subscription_active",
            organization_id=self.organization_id,
            subscription_status=SubscriptionStatus.ACTIVE,
            current_period_end=datetime.now(UTC) + timedelta(days=30),
            provider_subscription_id="play-subscription:test-digest",
            cancel_at_period_end=False,
        )

    async def acknowledge_subscription(self, **kwargs):
        self.acknowledgements = getattr(self, "acknowledgements", [])
        self.acknowledgements.append(kwargs)


def make_app(organization_id, *, role="manager", identity_error=None, rpc_result=None, rpc_error=None):
    identity = IdentityFake(organization_id, role=role, error=identity_error)
    db = SupabaseRpcFake(result=rpc_result, error=rpc_error)
    app = create_app(supabase_client=db, identity_provider=identity)
    app.state.billing_service = BillingService(db)
    app.state.google_play_subscription_service = GooglePlaySubscriptionService(
        client=db,
        verifier=PlayVerifierFake(organization_id),
    )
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


@pytest.mark.asyncio
async def test_google_play_purchase_activation_requires_owner_or_admin():
    organization_id = uuid4()
    app, _, db = make_app(organization_id, role="manager")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/billing/google-play/purchases",
            headers={"Authorization": "Bearer user-token"},
            json={
                "organization_id": str(organization_id),
                "package_name": "com.example.dingdang",
                "product_id": "dingdang.monthly",
                "purchase_token": "opaque-token",
            },
        )
    assert response.status_code == 403
    assert db.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["owner", "admin"])
async def test_google_play_purchase_activation_allows_owner_and_admin(role):
    organization_id = uuid4()
    rpc_result = [{
        "subscription_id": str(uuid4()),
        "plan_id": str(uuid4()),
        "subscription_status": "active",
        "current_period_end": (datetime.now(UTC) + timedelta(days=30)).isoformat(),
        "cancel_at_period_end": False,
        "was_replayed": False,
    }]
    app, identity, db = make_app(organization_id, role=role, rpc_result=rpc_result)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/billing/google-play/purchases",
            headers={"Authorization": "Bearer user-token"},
            json={
                "organization_id": str(organization_id),
                "package_name": "com.example.dingdang",
                "product_id": "dingdang.monthly",
                "purchase_token": "opaque-token",
            },
        )
    assert response.status_code == 200
    assert response.json()["status"] == "active"
    assert identity.calls == [("user-token", organization_id)]
    assert db.calls[0][0] == "apply_google_play_subscription"
    assert db.calls[0][2] == "user-token"
    assert "opaque-token" not in repr(db.calls[0][1])


@pytest.mark.asyncio
async def test_subscription_read_returns_only_current_tenant_safe_fields():
    organization_id = uuid4()
    app, identity, db = make_app(organization_id)
    db.read_result = [{
        "id": str(uuid4()),
        "plan_id": str(uuid4()),
        "provider": "google_play",
        "status": "active",
        "currency": "EUR",
        "current_period_start": "2026-11-27T00:00:00+00:00",
        "current_period_end": "2026-12-27T00:00:00+00:00",
        "cancel_at_period_end": False,
        "created_at": "2026-11-27T00:00:00+00:00",
        "updated_at": "2026-11-27T00:00:00+00:00",
        "provider_subscription_id": "must-not-be-exposed",
        "plan": {"id": str(uuid4()), "code": "basic", "name": "Basic",
                 "interval": "month", "price_minor": 999, "currency": "EUR"},
    }]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            f"/v1/billing/subscriptions/{organization_id}",
            headers={"Authorization": "Bearer user-token"},
        )
    assert response.status_code == 200
    assert response.json()["subscription"]["status"] == "active"
    assert "provider_subscription_id" not in response.json()["subscription"]
    assert identity.calls == [("user-token", organization_id)]
    table, params, max_rows, token = db.read_calls[0]
    assert table == "organization_subscriptions"
    assert params["organization_id"] == f"eq.{organization_id}"
    assert max_rows == 1
    assert token == "user-token"


@pytest.mark.asyncio
async def test_subscription_read_rejects_non_member_without_database_read():
    organization_id = uuid4()
    app, _, db = make_app(
        organization_id, identity_error=IdentityAuthorizationError("not a member")
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            f"/v1/billing/subscriptions/{organization_id}",
            headers={"Authorization": "Bearer user-token"},
        )
    assert response.status_code == 403
    assert db.read_calls == []

@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("amount_minor", "currency"),
    [
        (125, "eur"),
        (125, "1UR"),
        (125, "éUR"),
        (9_223_372_036_854_775_808, "EUR"),
    ],
)
async def test_billing_usage_endpoint_fails_closed_on_invalid_server_billing_values(
    amount_minor, currency
):
    organization_id = uuid4()
    rpc_result = [{
        "usage_record_id": str(uuid4()),
        "ledger_entry_id": str(uuid4()),
        "amount_minor": amount_minor,
        "currency": currency,
        "was_replayed": False,
    }]
    app, _, db = make_app(organization_id, rpc_result=rpc_result)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/billing/usage",
            headers={"Authorization": "Bearer user-token"},
            json={
                "organization_id": str(organization_id),
                "idempotency_key": "usage-invalid-server-result",
                "category": "compute",
                "quantity": "1",
                "unit": "second",
            },
        )
    assert response.status_code == 502
    assert db.calls[0][0] == "record_billing_usage"

