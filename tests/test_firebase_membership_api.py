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
        self.auth_tokens = []

    async def get_auth_user(self, access_token):
        self.auth_tokens.append(access_token)
        if access_token != "valid-supabase-token":
            request = httpx.Request("GET", "https://example.supabase.co/auth/v1/user")
            response = httpx.Response(401, request=request)
            raise httpx.HTTPStatusError("invalid token", request=request, response=response)
        return {"id": "a2430000-0000-4000-8000-000000000001"}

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


@pytest.mark.asyncio
async def test_identity_link_challenge_requires_and_verifies_both_identity_tokens():
    client, supabase = make_client()
    async with client:
        response = await client.post(
            "/v1/identity/link/challenges",
            headers={
                "Authorization": "Bearer valid-token",
                "X-Supabase-Access-Token": "valid-supabase-token",
            },
        )

    assert response.status_code == 201
    payload = response.json()
    assert len(payload["challenge"]) >= 32
    assert supabase.auth_tokens == ["valid-supabase-token"]
    assert supabase.calls[0][0] == "create_firebase_identity_link_challenge"
    assert supabase.calls[0][1]["p_firebase_uid"] == "verified-actor-uid"
    assert supabase.calls[0][1]["p_supabase_user_id"] == "a2430000-0000-4000-8000-000000000001"
    assert "p_token_hash" in supabase.calls[0][1]
    assert payload["challenge"] not in str(supabase.calls[0][1])


@pytest.mark.asyncio
async def test_identity_link_challenge_rejects_missing_or_invalid_supabase_proof():
    client, supabase = make_client()
    async with client:
        missing = await client.post(
            "/v1/identity/link/challenges",
            headers={"Authorization": "Bearer valid-token"},
        )
        invalid = await client.post(
            "/v1/identity/link/challenges",
            headers={
                "Authorization": "Bearer valid-token",
                "X-Supabase-Access-Token": "invalid-supabase-token",
            },
        )

    assert missing.status_code == 401
    assert invalid.status_code == 401
    assert supabase.calls == []


@pytest.mark.asyncio
async def test_identity_link_completion_hashes_challenge_and_uses_verified_firebase_uid():
    import hashlib

    client, supabase = make_client(result=2)
    challenge = "single-use-link-challenge-code-123456"
    async with client:
        response = await client.post(
            "/v1/identity/link/complete",
            headers={"Authorization": "Bearer valid-token"},
            json={"token": challenge},
        )

    assert response.status_code == 200
    assert response.json() == {"linked_memberships": 2, "status": "linked"}
    assert supabase.calls == [
        (
            "complete_firebase_identity_link",
            {
                "p_firebase_uid": "verified-actor-uid",
                "p_token_hash": hashlib.sha256(challenge.encode("utf-8")).hexdigest(),
            },
        )
    ]


@pytest.mark.asyncio
async def test_role_update_uses_verified_actor_and_transactional_rpc():
    client, supabase = make_client()
    async with client:
        response = await client.patch(
            f"/v1/organizations/{ORG}/members/target-uid/role",
            headers={"Authorization": "Bearer valid-token"},
            json={"role": "manager"},
        )

    assert response.status_code == 200
    assert response.json() == {"membership_id": str(MEMBER), "role": "manager"}
    assert supabase.calls == [
        (
            "set_firebase_org_member_role",
            {
                "p_actor_firebase_uid": "verified-actor-uid",
                "p_organization_id": str(ORG),
                "p_target_firebase_uid": "target-uid",
                "p_new_role": "manager",
            },
        )
    ]


@pytest.mark.asyncio
async def test_membership_audit_requires_admin_and_uses_bounded_pagination():
    client, supabase = make_client(result=[{"id": "event-1", "action": "provisioned"}])
    async with client:
        response = await client.get(
            f"/v1/organizations/{ORG}/membership-audit?limit=25&offset=50",
            headers={"Authorization": "Bearer valid-token"},
        )

    assert response.status_code == 200
    assert response.json() == [{"id": "event-1", "action": "provisioned"}]
    assert supabase.calls == [
        (
            "list_firebase_membership_events",
            {
                "p_actor_firebase_uid": "verified-actor-uid",
                "p_organization_id": str(ORG),
                "p_limit": 25,
                "p_offset": 50,
            },
        )
    ]


@pytest.mark.asyncio
async def test_membership_audit_rejects_out_of_range_pagination():
    client, supabase = make_client(result=[])
    async with client:
        response = await client.get(
            f"/v1/organizations/{ORG}/membership-audit?limit=101",
            headers={"Authorization": "Bearer valid-token"},
        )

    assert response.status_code == 422
    assert supabase.calls == []


@pytest.mark.asyncio
async def test_membership_audit_rejects_invalid_database_shape():
    client, _supabase = make_client(result={"unexpected": "object"})
    async with client:
        response = await client.get(
            f"/v1/organizations/{ORG}/membership-audit",
            headers={"Authorization": "Bearer valid-token"},
        )

    assert response.status_code == 503


@pytest.mark.asyncio
async def test_membership_audit_rejects_non_admin_before_database_read():
    client, supabase = make_client(role="operator", result=[])
    async with client:
        response = await client.get(
            f"/v1/organizations/{ORG}/membership-audit",
            headers={"Authorization": "Bearer valid-token"},
        )

    assert response.status_code == 403
    assert supabase.calls == []


@pytest.mark.asyncio
async def test_member_directory_requires_admin_and_uses_bounded_pagination():
    member = {
        "id": str(MEMBER),
        "firebase_uid": "member-firebase-uid",
        "role": "operator",
        "status": "active",
    }
    client, supabase = make_client(result=[member])
    async with client:
        response = await client.get(
            f"/v1/organizations/{ORG}/members?limit=20&offset=10",
            headers={"Authorization": "Bearer valid-token"},
        )

    assert response.status_code == 200
    assert response.json() == [member]
    assert supabase.calls == [
        (
            "list_firebase_org_members",
            {
                "p_actor_firebase_uid": "verified-actor-uid",
                "p_organization_id": str(ORG),
                "p_limit": 20,
                "p_offset": 10,
            },
        )
    ]


@pytest.mark.asyncio
async def test_member_directory_rejects_non_admin_before_database_read():
    client, supabase = make_client(role="operator")
    async with client:
        response = await client.get(
            f"/v1/organizations/{ORG}/members",
            headers={"Authorization": "Bearer valid-token"},
        )

    assert response.status_code == 403
    assert supabase.calls == []


@pytest.mark.asyncio
async def test_member_directory_rejects_out_of_range_pagination():
    client, supabase = make_client(result=[{"id": str(MEMBER)}])
    async with client:
        response = await client.get(
            f"/v1/organizations/{ORG}/members?offset=10001",
            headers={"Authorization": "Bearer valid-token"},
        )

    assert response.status_code == 422
    assert supabase.calls == []


@pytest.mark.asyncio
async def test_invitation_directory_requires_admin_and_uses_bounded_pagination():
    invite = {
        "id": str(MEMBER),
        "role": "operator",
        "created_by_firebase_uid": "verified-actor-uid",
        "accepted_at": None,
        "revoked_at": None,
    }
    client, supabase = make_client(result=[invite])
    async with client:
        response = await client.get(
            f"/v1/organizations/{ORG}/invites?limit=15&offset=5",
            headers={"Authorization": "Bearer valid-token"},
        )

    assert response.status_code == 200
    assert response.json() == [invite]
    assert supabase.calls == [
        (
            "list_firebase_org_invites",
            {
                "p_actor_firebase_uid": "verified-actor-uid",
                "p_organization_id": str(ORG),
                "p_limit": 15,
                "p_offset": 5,
            },
        )
    ]


@pytest.mark.asyncio
async def test_invitation_directory_rejects_non_admin_before_database_read():
    client, supabase = make_client(role="operator")
    async with client:
        response = await client.get(
            f"/v1/organizations/{ORG}/invites",
            headers={"Authorization": "Bearer valid-token"},
        )

    assert response.status_code == 403
    assert supabase.calls == []


@pytest.mark.asyncio
async def test_invitation_directory_rejects_out_of_range_pagination():
    client, supabase = make_client(result=[{"id": str(MEMBER)}])
    async with client:
        response = await client.get(
            f"/v1/organizations/{ORG}/invites?limit=0",
            headers={"Authorization": "Bearer valid-token"},
        )

    assert response.status_code == 422
    assert supabase.calls == []


@pytest.mark.asyncio
async def test_membership_api_rejects_oversized_firebase_bearer_token():
    client, supabase = make_client()
    async with client:
        response = await client.get(
            f"/v1/organizations/{ORG}/members",
            headers={"Authorization": "Bearer " + ("x" * 16_385)},
        )

    assert response.status_code == 401
    assert supabase.calls == []


@pytest.mark.asyncio
async def test_identity_link_challenge_rejects_oversized_supabase_bearer_token():
    client, supabase = make_client()
    async with client:
        response = await client.post(
            "/v1/identity/link/challenges",
            headers={
                "Authorization": "Bearer valid-token",
                "X-Supabase-Access-Token": "x" * 16_385,
            },
        )

    assert response.status_code == 401
    assert supabase.auth_tokens == []


@pytest.mark.asyncio
async def test_identity_link_status_requires_and_verifies_both_identity_proofs():
    client, supabase = make_client(result=str(MEMBER))
    async with client:
        response = await client.get(
            "/v1/identity/link/status",
            headers={
                "Authorization": "Bearer valid-token",
                "X-Supabase-Access-Token": "valid-supabase-token",
            },
        )

    assert response.status_code == 200
    assert response.json() == {"linked": True}
    assert supabase.auth_tokens == ["valid-supabase-token"]
    assert supabase.calls == [
        (
            "resolve_firebase_supabase_user_id",
            {"p_firebase_uid": "verified-actor-uid"},
        )
    ]


@pytest.mark.asyncio
async def test_identity_link_status_returns_false_for_unlinked_or_mismatched_accounts():
    unlinked_client, unlinked_supabase = make_client()
    unlinked_supabase.result = None
    mismatched_client, _mismatched_supabase = make_client(
        result="a2430000-0000-4000-8000-000000000099"
    )
    async with unlinked_client, mismatched_client:
        unlinked = await unlinked_client.get(
            "/v1/identity/link/status",
            headers={
                "Authorization": "Bearer valid-token",
                "X-Supabase-Access-Token": "valid-supabase-token",
            },
        )
        mismatched = await mismatched_client.get(
            "/v1/identity/link/status",
            headers={
                "Authorization": "Bearer valid-token",
                "X-Supabase-Access-Token": "valid-supabase-token",
            },
        )

    assert unlinked.status_code == 200
    assert unlinked.json() == {"linked": False}
    assert mismatched.status_code == 200
    assert mismatched.json() == {"linked": False}
    assert unlinked_supabase.calls[0][0] == "resolve_firebase_supabase_user_id"


@pytest.mark.asyncio
async def test_identity_link_status_rejects_missing_or_invalid_supabase_proof():
    client, supabase = make_client()
    async with client:
        missing = await client.get(
            "/v1/identity/link/status",
            headers={"Authorization": "Bearer valid-token"},
        )
        invalid = await client.get(
            "/v1/identity/link/status",
            headers={
                "Authorization": "Bearer valid-token",
                "X-Supabase-Access-Token": "invalid-supabase-token",
            },
        )

    assert missing.status_code == 401
    assert invalid.status_code == 401
    assert supabase.calls == []
