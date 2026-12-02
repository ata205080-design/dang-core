from uuid import uuid4

import httpx
import pytest

from dang.app import create_app
from dang.integrations.supabase_identity import IdentityAuthenticationError


class IdentityFake:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    async def authenticate_user(self, *, access_token):
        self.calls.append(access_token)
        if self.error:
            raise self.error
        return uuid4()


class SupabaseReadFake:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    async def select_active_billing_plans(self, *, access_token):
        self.calls.append(("billing_plans", {
            "is_active": "eq.true",
            "limit": "100",
        }, 100, access_token))
        return self.rows


def make_app(rows=None, identity_error=None):
    identity = IdentityFake(identity_error)
    database = SupabaseReadFake(rows or [])
    app = create_app(supabase_client=database, identity_provider=identity)
    return app, identity, database


@pytest.mark.asyncio
async def test_authenticated_plan_catalog_returns_active_safe_fields():
    plan_id = str(uuid4())
    app, identity, database = make_app([{
        "id": plan_id,
        "code": "pro-monthly",
        "name": "Pro Monthly",
        "currency": "EUR",
        "interval": "month",
        "price_minor": 1299,
        "included_usage": {"model_input": 100000},
        "features": {"rag": True, "tools": True},
        "google_play_product_id": "dingdang_pro_monthly",
        "is_active": True,
        "internal_cost_basis": 77,
        "created_at": "2026-11-27T00:00:00+00:00",
    }])
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/v1/billing/plans",
            headers={"Authorization": "Bearer user-token"},
        )

    assert response.status_code == 200
    assert identity.calls == ["user-token"]
    assert response.json()["plans"] == [{
        "id": plan_id,
        "code": "pro-monthly",
        "name": "Pro Monthly",
        "currency": "EUR",
        "interval": "month",
        "price_minor": 1299,
        "included_usage": {"model_input": 100000},
        "features": {"rag": True, "tools": True},
        "google_play_product_id": "dingdang_pro_monthly",
    }]
    table, params, max_rows, token = database.calls[0]
    assert table == "billing_plans"
    assert params["is_active"] == "eq.true"
    assert params["limit"] == "100"
    assert max_rows == 100
    assert token == "user-token"


@pytest.mark.asyncio
async def test_plan_catalog_rejects_invalid_user_token():
    app, _, database = make_app(identity_error=IdentityAuthenticationError("invalid"))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/v1/billing/plans",
            headers={"Authorization": "Bearer invalid-token"},
        )

    assert response.status_code == 401
    assert database.calls == []


@pytest.mark.asyncio
async def test_plan_catalog_returns_empty_list_when_no_active_plans_exist():
    app, _, database = make_app([])
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/v1/billing/plans",
            headers={"Authorization": "Bearer user-token"},
        )

    assert response.status_code == 200
    assert response.json() == {"plans": []}
    assert database.calls[0][0] == "billing_plans"
