from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest

from dang.app import create_app
from dang.billing.contracts import SubscriptionStatus, VerifiedProviderEvent
from dang.billing.google_play import google_play_purchase_token_fingerprint
from dang.billing.google_play import PurchaseVerificationRejectedError
from dang.billing.google_play_service import GooglePlaySubscriptionService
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
    app.state.google_play_subscription_service = GooglePlaySubscriptionService(
        client=db,
        verifier=PlayVerifierFake(organization_id),
    )
    return app, identity, db


@pytest.mark.asyncio
@pytest.mark.parametrize("quantity", ["1", "999999999999", "0.00000001"])
async def test_client_declared_billing_usage_is_retired_without_database_access(quantity):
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
                "idempotency_key": "client-forged-usage",
                "category": "compute",
                "quantity": quantity,
                "unit": "second",
                "provider": "attacker",
                "model": "forged-model",
                "metadata": {"source": "client"},
            },
        )
    assert response.status_code == 410
    assert "trusted server execution telemetry" in response.json()["detail"]
    assert identity.calls == []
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
    assert db.calls[0][2] is None
    assert db.calls[0][1]["p_organization_id"] == str(organization_id)
    assert db.calls[0][1]["p_provider_token_fingerprint"] == google_play_purchase_token_fingerprint(
        "com.example.dingdang", "opaque-token"
    )
    assert "opaque-token" not in repr(db.calls[0][1])


@pytest.mark.asyncio
async def test_google_play_verification_failure_never_calls_privileged_entitlement_rpc():
    organization_id = uuid4()

    class RejectingVerifier:
        async def verify_subscription(self, **kwargs):
            raise PurchaseVerificationRejectedError("invalid purchase proof")

    app, identity, db = make_app(organization_id, role="owner")
    app.state.google_play_subscription_service = GooglePlaySubscriptionService(
        client=db,
        verifier=RejectingVerifier(),
    )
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
                "purchase_token": "unverified-token",
            },
        )

    assert response.status_code == 422
    assert identity.calls == [("user-token", organization_id)]
    assert db.calls == []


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

