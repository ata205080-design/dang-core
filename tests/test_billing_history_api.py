from uuid import uuid4

import httpx
import pytest

from dang.app import create_app
from dang.integrations.supabase_identity import (
    AuthenticatedOrganizationUser,
    IdentityAuthorizationError,
)


class IdentityFake:
    def __init__(self, organization_id, error=None):
        self.organization_id = organization_id
        self.error = error

    async def authenticate(self, *, access_token, organization_id):
        if self.error:
            raise self.error
        return AuthenticatedOrganizationUser(
            user_id=uuid4(), organization_id=self.organization_id, role="viewer"
        )


class SupabaseReadFake:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    async def select_many(self, table, params, *, max_rows=100, access_token=None):
        self.calls.append((table, params, max_rows, access_token))
        return self.rows


def make_app(organization_id, rows=None, identity_error=None):
    db = SupabaseReadFake(rows or [])
    app = create_app(
        supabase_client=db,
        identity_provider=IdentityFake(organization_id, error=identity_error),
    )
    return app, db


@pytest.mark.asyncio
async def test_billing_ledger_is_tenant_scoped_and_uses_bounded_pagination():
    organization_id = uuid4()
    rows = [
        {
            "id": str(uuid4()),
            "entry_type": "refund",
            "amount_minor": 500,
            "currency": "EUR",
            "source_type": "google_play",
            "description": "Subscription refund",
            "created_at": "2026-11-27T10:00:00+00:00",
            "provider_event_id": "must-not-be-exposed",
        },
        {
            "id": str(uuid4()),
            "entry_type": "charge",
            "amount_minor": 999,
            "currency": "EUR",
            "source_type": "usage",
            "description": "Usage charge",
            "created_at": "2026-11-26T10:00:00+00:00",
        },
    ]
    app, db = make_app(organization_id, rows)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            f"/v1/billing/ledger/{organization_id}?limit=1&offset=0",
            headers={"Authorization": "Bearer user-token"},
        )

    assert response.status_code == 200
    body = response.json()
    assert len(body["entries"]) == 1
    assert body["entries"][0]["entry_type"] == "refund"
    assert "provider_event_id" not in body["entries"][0]
    assert body["has_more"] is True
    assert body["next_offset"] == 1
    table, params, max_rows, token = db.calls[0]
    assert table == "billing_ledger_entries"
    assert params["organization_id"] == f"eq.{organization_id}"
    assert params["limit"] == "2"
    assert max_rows == 101
    assert token == "user-token"


@pytest.mark.asyncio
async def test_billing_ledger_rejects_non_member_before_database_read():
    organization_id = uuid4()
    app, db = make_app(
        organization_id,
        identity_error=IdentityAuthorizationError("not a member"),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            f"/v1/billing/ledger/{organization_id}",
            headers={"Authorization": "Bearer user-token"},
        )

    assert response.status_code == 403
    assert db.calls == []


@pytest.mark.asyncio
async def test_billing_ledger_rejects_unbounded_page_size():
    organization_id = uuid4()
    app, db = make_app(organization_id)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            f"/v1/billing/ledger/{organization_id}?limit=1000",
            headers={"Authorization": "Bearer user-token"},
        )

    assert response.status_code == 422
    assert db.calls == []
