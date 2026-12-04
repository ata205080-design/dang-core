from __future__ import annotations

from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI

from dang.chat.auth import ChatAuthenticationError, ChatAuthorizationError
from dang.chat.membership_api import build_firebase_membership_router

ORG = UUID("a1000000-0000-4000-8000-000000000001")
MEMBER = UUID("a2430000-0000-4000-8000-000000000001")


class Verifier:
    async def verify(self, token: str) -> str:
        if token != "valid-token":
            raise ChatAuthenticationError("invalid")
        return "verified-actor-uid"


class Memberships:
    def __init__(self, role="owner"):
        self.role = role

    async def resolve(self, uid, organization_id):
        assert uid == "verified-actor-uid"
        assert organization_id == ORG
        if self.role is None:
            raise ChatAuthorizationError("not a member")
        return type("Principal", (), {"role": self.role})()


class Supabase:
    def __init__(self, result=None, error=None):
        self.result = result or str(MEMBER)
        self.error = error
        self.calls = []

    async def rpc(self, name, payload):
        self.calls.append((name, payload))
        if self.error:
            raise self.error
        return self.result


def make_client(*, role="owner", result=None, error=None):
    supabase = Supabase(result=result, error=error)
    app = FastAPI()
    app.include_router(
        build_firebase_membership_router(
            verifier=Verifier(),
            memberships=Memberships(role),
            supabase_client=supabase,
        )
    )
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ), supabase


@pytest.mark.asyncio
async def test_provision_member_uses_verified_actor_and_database_rpc():
    client, supabase = make_client()
    async with client:
        response = await client.post(
            f"/v1/organizations/{ORG}/members",
            headers={"Authorization": "Bearer valid-token"},
            json={"firebase_uid": "new-member-uid", "role": "operator"},
        )

    assert response.status_code == 201
    assert response.json() == {"membership_id": str(MEMBER), "status": "active"}
    assert supabase.calls == [
        (
            "provision_firebase_org_member",
            {
                "p_actor_firebase_uid": "verified-actor-uid",
                "p_organization_id": str(ORG),
                "p_target_firebase_uid": "new-member-uid",
                "p_role": "operator",
            },
        )
    ]


@pytest.mark.asyncio
async def test_member_status_update_uses_verified_actor_and_rpc():
    client, supabase = make_client()
    async with client:
        response = await client.patch(
            f"/v1/organizations/{ORG}/members/target-uid",
            headers={"Authorization": "Bearer valid-token"},
            json={"status": "suspended"},
        )

    assert response.status_code == 200
    assert response.json() == {"membership_id": str(MEMBER), "status": "suspended"}
    assert supabase.calls[0][0] == "set_firebase_org_member_status"
    assert supabase.calls[0][1]["p_actor_firebase_uid"] == "verified-actor-uid"


@pytest.mark.asyncio
async def test_membership_admin_api_rejects_non_admin_before_rpc():
    client, supabase = make_client(role="operator")
    async with client:
        response = await client.post(
            f"/v1/organizations/{ORG}/members",
            headers={"Authorization": "Bearer valid-token"},
            json={"firebase_uid": "new-member-uid", "role": "viewer"},
        )

    assert response.status_code == 403
    assert supabase.calls == []


@pytest.mark.asyncio
async def test_membership_admin_api_rejects_unverified_actor():
    client, supabase = make_client()
    async with client:
        response = await client.post(
            f"/v1/organizations/{ORG}/members",
            headers={"Authorization": "Bearer invalid-token"},
            json={"firebase_uid": "new-member-uid", "role": "viewer"},
        )

    assert response.status_code == 401
    assert supabase.calls == []


@pytest.mark.asyncio
async def test_membership_admin_api_rejects_client_supplied_actor_or_role_fields():
    client, supabase = make_client()
    async with client:
        response = await client.post(
            f"/v1/organizations/{ORG}/members",
            headers={"Authorization": "Bearer valid-token"},
            json={
                "firebase_uid": "new-member-uid",
                "role": "viewer",
                "actor_firebase_uid": "attacker",
            },
        )

    assert response.status_code == 422
    assert supabase.calls == []


@pytest.mark.asyncio
async def test_membership_admin_api_maps_last_owner_conflict():
    request = httpx.Request("POST", "https://example.supabase.co/rest/v1/rpc/set_firebase_org_member_status")
    response = httpx.Response(
        400,
        request=request,
        json={"code": "23514", "message": "last owner"},
    )
    error = httpx.HTTPStatusError("conflict", request=request, response=response)
    client, _supabase = make_client(error=error)
    async with client:
        result = await client.patch(
            f"/v1/organizations/{ORG}/members/owner-uid",
            headers={"Authorization": "Bearer valid-token"},
            json={"status": "revoked"},
        )

    assert result.status_code == 409
    assert result.json()["detail"] == "Membership state conflicts with the requested change"


@pytest.mark.asyncio
async def test_create_invite_persists_only_token_hash_and_returns_one_time_token():
    import hashlib

    client, supabase = make_client()
    async with client:
        response = await client.post(
            f"/v1/organizations/{ORG}/invites",
            headers={"Authorization": "Bearer valid-token"},
            json={"role": "operator"},
        )

    assert response.status_code == 201
    payload = response.json()
    assert payload["role"] == "operator"
    assert len(payload["token"]) >= 32
    assert supabase.calls[0][0] == "create_firebase_org_invite"
    assert supabase.calls[0][1]["p_token_hash"] == hashlib.sha256(
        payload["token"].encode("utf-8")
    ).hexdigest()
    assert "token" not in supabase.calls[0][1]


@pytest.mark.asyncio
async def test_accept_invite_hashes_code_and_uses_verified_firebase_uid():
    import hashlib

    client, supabase = make_client()
    invite_token = "one-time-invitation-token-value-123456"
    async with client:
        response = await client.post(
            "/v1/organizations/invitations/accept",
            headers={"Authorization": "Bearer valid-token"},
            json={"token": invite_token},
        )

    assert response.status_code == 201
    assert supabase.calls == [
        (
            "accept_firebase_org_invite",
            {
                "p_token_hash": hashlib.sha256(invite_token.encode("utf-8")).hexdigest(),
                "p_firebase_uid": "verified-actor-uid",
            },
        )
    ]


@pytest.mark.asyncio
async def test_revoke_invite_requires_admin_and_calls_transactional_rpc():
    client, supabase = make_client(result=True)
    invite_id = UUID("a2430000-0000-4000-8000-000000000099")
    async with client:
        response = await client.delete(
            f"/v1/organizations/{ORG}/invites/{invite_id}",
            headers={"Authorization": "Bearer valid-token"},
        )

    assert response.status_code == 200
    assert response.json() == {"revoked": True}
    assert supabase.calls[0][0] == "revoke_firebase_org_invite"
    assert supabase.calls[0][1]["p_actor_firebase_uid"] == "verified-actor-uid"
