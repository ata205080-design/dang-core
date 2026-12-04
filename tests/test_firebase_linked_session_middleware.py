from __future__ import annotations

from uuid import UUID

import httpx
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from dang.chat.auth import ChatAuthenticationError, ChatAuthenticationUnavailableError
from dang.chat.linked_session_middleware import FirebaseLinkedSessionMiddleware
from dang.integrations.supabase_identity import (
    IdentityAuthenticationError,
    IdentityProviderUnavailableError,
)

SUPABASE_USER_ID = UUID("a2440000-0000-4000-8000-000000000001")


class Verifier:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    async def verify(self, token: str) -> str:
        self.calls.append(token)
        if self.error:
            raise self.error
        if token != "valid-firebase-token":
            raise ChatAuthenticationError("invalid Firebase token")
        return "linked-firebase-uid"


class IdentityProvider:
    def __init__(self, user_id=SUPABASE_USER_ID, error=None):
        self.user_id = user_id
        self.error = error
        self.calls = []

    async def authenticate_user(self, *, access_token: str) -> UUID:
        self.calls.append(access_token)
        if self.error:
            raise self.error
        if access_token != "valid-supabase-token":
            raise IdentityAuthenticationError("invalid Supabase token")
        return self.user_id


class Supabase:
    def __init__(self, mapping=str(SUPABASE_USER_ID), error=None):
        self.mapping = mapping
        self.error = error
        self.calls = []

    async def rpc(self, name, payload):
        self.calls.append((name, payload))
        if self.error:
            raise self.error
        return self.mapping


def make_client(*, verifier=None, identity_provider=None, supabase=None, require_linked_session=False):
    app = FastAPI()
    app.add_middleware(
        FirebaseLinkedSessionMiddleware,
        verifier=verifier or Verifier(),
        identity_provider=identity_provider or IdentityProvider(),
        supabase_client=supabase or Supabase(),
        require_linked_session=require_linked_session,
    )

    @app.get("/protected")
    async def protected(request: Request):
        return {
            "firebase_uid": getattr(request.state, "firebase_uid", None),
            "supabase_user_id": (
                str(request.state.supabase_user_id)
                if hasattr(request.state, "supabase_user_id")
                else None
            ),
        }

    @app.get("/v1/chat")
    async def firebase_native_chat():
        return {"ok": True}

    @app.get("/v1/health")
    async def health():
        return {"status": "ok"}

    @app.get("/v1/identity/link/status")
    async def identity_link_status():
        return {"linked": False}

    @app.get("/v1/organizations/{organization_id}/membership-audit")
    async def firebase_native_membership_audit(organization_id: str):
        return {"organization_id": organization_id}

    @app.get("/v1/other/members-secret")
    async def non_firebase_members_route():
        return {"ok": True}

    return TestClient(app)


def test_legacy_supabase_session_remains_compatible_without_firebase_header():
    verifier = Verifier()
    identity = IdentityProvider()
    supabase = Supabase()
    client = make_client(verifier=verifier, identity_provider=identity, supabase=supabase)

    response = client.get(
        "/protected",
        headers={"Authorization": "Bearer valid-supabase-token"},
    )

    assert response.status_code == 200
    assert response.json() == {"firebase_uid": None, "supabase_user_id": None}
    assert verifier.calls == []
    assert identity.calls == []
    assert supabase.calls == []


def test_linked_session_requires_both_verified_tokens_and_matching_database_mapping():
    verifier = Verifier()
    identity = IdentityProvider()
    supabase = Supabase()
    client = make_client(verifier=verifier, identity_provider=identity, supabase=supabase)

    response = client.get(
        "/protected",
        headers={
            "Authorization": "Bearer valid-supabase-token",
            "X-Firebase-ID-Token": "valid-firebase-token",
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "firebase_uid": "linked-firebase-uid",
        "supabase_user_id": str(SUPABASE_USER_ID),
    }
    assert verifier.calls == ["valid-firebase-token"]
    assert identity.calls == ["valid-supabase-token"]
    assert supabase.calls == [
        (
            "resolve_firebase_supabase_user_id",
            {"p_firebase_uid": "linked-firebase-uid"},
        )
    ]


def test_linked_session_rejects_mismatched_firebase_and_supabase_identities():
    client = make_client(supabase=Supabase(mapping="a2440000-0000-4000-8000-000000000099"))

    response = client.get(
        "/protected",
        headers={
            "Authorization": "Bearer valid-supabase-token",
            "X-Firebase-ID-Token": "valid-firebase-token",
        },
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Firebase and Supabase identities do not match"


def test_linked_session_rejects_missing_supabase_bearer_token():
    client = make_client()

    response = client.get(
        "/protected",
        headers={"X-Firebase-ID-Token": "valid-firebase-token"},
    )

    assert response.status_code == 401


def test_linked_session_rejects_invalid_firebase_token():
    client = make_client()

    response = client.get(
        "/protected",
        headers={
            "Authorization": "Bearer valid-supabase-token",
            "X-Firebase-ID-Token": "invalid",
        },
    )

    assert response.status_code == 401


def test_linked_session_rejects_unlinked_firebase_identity():
    client = make_client(supabase=Supabase(mapping=None))

    response = client.get(
        "/protected",
        headers={
            "Authorization": "Bearer valid-supabase-token",
            "X-Firebase-ID-Token": "valid-firebase-token",
        },
    )

    assert response.status_code == 403


def test_linked_session_fails_closed_when_mapping_service_is_unavailable():
    request = httpx.Request("POST", "https://example.supabase.co/rest/v1/rpc/resolve_firebase_supabase_user_id")
    response = httpx.Response(503, request=request)
    error = httpx.HTTPStatusError("unavailable", request=request, response=response)
    client = make_client(supabase=Supabase(error=error))

    result = client.get(
        "/protected",
        headers={
            "Authorization": "Bearer valid-supabase-token",
            "X-Firebase-ID-Token": "valid-firebase-token",
        },
    )

    assert result.status_code == 503


def test_linked_session_fails_closed_when_firebase_auth_is_unavailable():
    client = make_client(verifier=Verifier(error=ChatAuthenticationUnavailableError("offline")))

    response = client.get(
        "/protected",
        headers={
            "Authorization": "Bearer valid-supabase-token",
            "X-Firebase-ID-Token": "valid-firebase-token",
        },
    )

    assert response.status_code == 503


def test_linked_session_fails_closed_when_supabase_auth_is_unavailable():
    client = make_client(
        identity_provider=IdentityProvider(error=IdentityProviderUnavailableError("offline"))
    )

    response = client.get(
        "/protected",
        headers={
            "Authorization": "Bearer valid-supabase-token",
            "X-Firebase-ID-Token": "valid-firebase-token",
        },
    )

    assert response.status_code == 503


def test_linked_session_rejects_invalid_supabase_token():
    client = make_client()

    response = client.get(
        "/protected",
        headers={
            "Authorization": "Bearer invalid-supabase-token",
            "X-Firebase-ID-Token": "valid-firebase-token",
        },
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Supabase access token is invalid"


def test_firebase_native_routes_bypass_optional_dual_token_middleware():
    identity = IdentityProvider()
    client = make_client(identity_provider=identity, require_linked_session=True)

    response = client.get(
        "/v1/chat",
        headers={
            "Authorization": "Bearer valid-firebase-token",
            "X-Firebase-ID-Token": "valid-firebase-token",
        },
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert identity.calls == []


def test_firebase_membership_audit_route_bypasses_legacy_dual_token_bridge():
    identity = IdentityProvider()
    client = make_client(identity_provider=identity, require_linked_session=True)
    organization_id = "a1000000-0000-4000-8000-000000000001"

    response = client.get(
        f"/v1/organizations/{organization_id}/membership-audit",
        headers={
            "Authorization": "Bearer valid-firebase-token",
            "X-Firebase-ID-Token": "valid-firebase-token",
        },
    )

    assert response.status_code == 200
    assert response.json() == {"organization_id": organization_id}
    assert identity.calls == []


def test_linked_session_rollout_gate_rejects_legacy_only_requests():
    identity = IdentityProvider()
    client = make_client(
        identity_provider=identity,
        require_linked_session=True,
    )

    response = client.get(
        "/protected",
        headers={"Authorization": "Bearer valid-supabase-token"},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "A linked Firebase ID token is required"
    assert identity.calls == []


def test_linked_session_rollout_gate_accepts_matching_dual_identity():
    client = make_client(require_linked_session=True)

    response = client.get(
        "/protected",
        headers={
            "Authorization": "Bearer valid-supabase-token",
            "X-Firebase-ID-Token": "valid-firebase-token",
        },
    )

    assert response.status_code == 200
    assert response.json()["firebase_uid"] == "linked-firebase-uid"


def test_linked_session_rollout_gate_does_not_exempt_unrelated_members_substrings():
    client = make_client(require_linked_session=True)

    response = client.get(
        "/v1/other/members-secret",
        headers={"Authorization": "Bearer valid-supabase-token"},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "A linked Firebase ID token is required"


def test_health_endpoint_remains_public_when_linked_session_enforcement_is_enabled():
    client = make_client(require_linked_session=True)

    response = client.get("/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_identity_link_status_route_is_exempt_from_legacy_session_gate():
    identity = IdentityProvider()
    client = make_client(
        identity_provider=identity,
        require_linked_session=True,
    )

    response = client.get(
        "/v1/identity/link/status",
        headers={"Authorization": "Bearer valid-firebase-token"},
    )

    assert response.status_code == 200
    assert response.json() == {"linked": False}
    assert identity.calls == []
