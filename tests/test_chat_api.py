from __future__ import annotations

from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI

from dang.chat.api import InMemoryChatQuota, build_chat_router
from dang.chat.auth import (
    ChatAuthenticationError,
    ChatAuthenticationUnavailableError,
    ChatAuthorizationError,
    ChatMembershipUnavailableError,
    ChatQuotaExceededError,
    ChatQuotaUnavailableError,
    EnvironmentMembershipStub,
)


CHAT_ORG_ID = "a1000000-0000-4000-8000-000000000001"


class VerifierFake:
    async def verify(self, token: str) -> str:
        if token != "valid-firebase-token":
            raise ChatAuthenticationError("invalid token")
        return "firebase-uid-123"


class GeminiFake:
    def __init__(self) -> None:
        self.calls = []

    async def stream(self, prompt: str, *, language: str):
        self.calls.append((prompt, language))
        yield "Hello "
        yield "from Gemini"


async def client_for(app: FastAPI):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def make_app(*, memberships=None, quota=None, gemini=None):
    provider = gemini or GeminiFake()
    app = FastAPI()
    app.include_router(
        build_chat_router(
            verifier=VerifierFake(),
            memberships=memberships or EnvironmentMembershipStub(
                {"firebase-uid-123": {"organization_id": "a1000000-0000-4000-8000-000000000001", "role": "operator"}}
            ),
            quota=quota or InMemoryChatQuota(),
            gemini=provider,
        )
    )
    return app, provider


@pytest.mark.asyncio
async def test_chat_streams_sse_after_firebase_membership_and_quota():
    app, gemini = make_app()
    async with await client_for(app) as client:
        response = await client.post(
            "/v1/chat",
            headers={"Authorization": "Bearer valid-firebase-token"},
            json={"message": "Say hello", "language": "en", "organization_id": CHAT_ORG_ID},
        )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert 'event: delta\ndata: {"text": "Hello "}' in response.text
    assert 'event: delta\ndata: {"text": "from Gemini"}' in response.text
    assert "event: done" in response.text
    assert gemini.calls == [("Say hello", "en")]


@pytest.mark.asyncio
async def test_chat_rejects_invalid_firebase_token_before_gemini():
    app, gemini = make_app()
    async with await client_for(app) as client:
        response = await client.post(
            "/v1/chat",
            headers={"Authorization": "Bearer wrong"},
            json={"message": "hello", "organization_id": CHAT_ORG_ID},
        )
    assert response.status_code == 401
    assert gemini.calls == []



@pytest.mark.asyncio
async def test_chat_returns_503_when_database_membership_is_unavailable():
    class UnavailableMembership:
        async def resolve(self, _uid, _organization_id):
            raise ChatMembershipUnavailableError("database unavailable")

    app, gemini = make_app(memberships=UnavailableMembership())
    async with await client_for(app) as client:
        response = await client.post(
            "/v1/chat",
            headers={"Authorization": "Bearer valid-firebase-token"},
            json={"message": "hello", "organization_id": CHAT_ORG_ID},
        )
    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Database membership verification is temporarily unavailable"
    )
    assert gemini.calls == []


@pytest.mark.asyncio
async def test_environment_membership_stub_rejects_unassigned_organization():
    stub = EnvironmentMembershipStub(
        {"firebase-uid-123": {"organization_id": CHAT_ORG_ID, "role": "operator"}}
    )

    with pytest.raises(ChatAuthorizationError, match="Active organization membership"):
        await stub.resolve(
            "firebase-uid-123",
            UUID("a1000000-0000-4000-8000-000000000099"),
        )


@pytest.mark.asyncio
async def test_chat_rejects_user_without_membership():
    app, gemini = make_app(memberships=EnvironmentMembershipStub({}))
    async with await client_for(app) as client:
        response = await client.post(
            "/v1/chat",
            headers={"Authorization": "Bearer valid-firebase-token"},
            json={"message": "hello", "organization_id": CHAT_ORG_ID},
        )
    assert response.status_code == 403
    assert gemini.calls == []



@pytest.mark.asyncio
async def test_chat_rejects_unassigned_organization_selector():
    app, gemini = make_app()
    async with await client_for(app) as client:
        response = await client.post(
            "/v1/chat",
            headers={"Authorization": "Bearer valid-firebase-token"},
            json={
                "message": "hello",
                "organization_id": "a1000000-0000-4000-8000-000000000099",
            },
        )

    assert response.status_code == 403
    assert gemini.calls == []


@pytest.mark.asyncio
async def test_chat_quota_is_checked_before_gemini():
    app, gemini = make_app(quota=InMemoryChatQuota(requests_per_minute=0))
    async with await client_for(app) as client:
        response = await client.post(
            "/v1/chat",
            headers={"Authorization": "Bearer valid-firebase-token"},
            json={"message": "hello", "organization_id": CHAT_ORG_ID},
        )
    assert response.status_code == 429
    assert gemini.calls == []


@pytest.mark.asyncio
async def test_chat_returns_503_when_quota_backend_is_unavailable():
    class UnavailableQuota:
        async def check(self, user_id: str, organization_id: str) -> None:
            raise ChatQuotaUnavailableError("Redis unavailable")

    app, gemini = make_app(quota=UnavailableQuota())
    async with await client_for(app) as client:
        response = await client.post(
            "/v1/chat",
            headers={"Authorization": "Bearer valid-firebase-token"},
            json={"message": "hello", "organization_id": CHAT_ORG_ID},
        )
    assert response.status_code == 503
    assert response.json()["detail"] == "Chat quota service is unavailable"
    assert gemini.calls == []


@pytest.mark.asyncio
async def test_chat_does_not_accept_client_supplied_tenant_or_role():
    app, gemini = make_app()
    async with await client_for(app) as client:
        response = await client.post(
            "/v1/chat",
            headers={"Authorization": "Bearer valid-firebase-token"},
            json={
                "message": "hello",
                "organization_id": "a1000000-0000-4000-8000-000000000099",
                "role": "owner",
            },
        )
    assert response.status_code == 422
    assert gemini.calls == []


@pytest.mark.parametrize(
    "memberships",
    [
        {1: {"organization_id": "a1000000-0000-4000-8000-000000000001", "role": "operator"}},
        {" ": {"organization_id": "a1000000-0000-4000-8000-000000000001", "role": "operator"}},
        {"firebase-uid": {"organization_id": "", "role": "operator"}},
        {"firebase-uid": {"organization_id": "not-a-uuid", "role": "operator"}},
        {"firebase-uid": {"organization_id": "a1000000-0000-4000-8000-000000000001", "role": "superadmin"}},
        {"firebase-uid": {"organization_id": "a1000000-0000-4000-8000-000000000001", "role": "operator", "tenant": "spoof"}},
    ],
)
def test_membership_allowlist_rejects_malformed_entries(memberships):
    with pytest.raises((TypeError, ValueError)):
        EnvironmentMembershipStub(memberships)


@pytest.mark.asyncio
async def test_membership_allowlist_copies_validated_entries():
    memberships = {
        "firebase-uid-123": {"organization_id": "a1000000-0000-4000-8000-000000000001", "role": "operator"}
    }
    stub = EnvironmentMembershipStub(memberships)
    memberships["firebase-uid-123"]["role"] = "owner"

    principal = await stub.resolve("firebase-uid-123", UUID(CHAT_ORG_ID))
    assert principal.role == "operator"


def test_membership_json_rejects_duplicate_keys():
    raw = (
        '{"firebase-uid":{"organization_id":"a1000000-0000-4000-8000-000000000001","role":"viewer"},'
        '"firebase-uid":{"organization_id":"a1000000-0000-4000-8000-000000000099","role":"owner"}}'
    )
    with pytest.raises(ValueError, match="duplicate keys"):
        EnvironmentMembershipStub.from_json(raw)


def test_membership_json_rejects_oversized_input():
    with pytest.raises(ValueError, match="64 KiB"):
        EnvironmentMembershipStub.from_json(" " * 65_537)


def test_membership_json_rejects_non_object_root():
    with pytest.raises(TypeError, match="JSON object"):
        EnvironmentMembershipStub.from_json("[]")


@pytest.mark.asyncio
async def test_membership_json_parses_valid_allowlist():
    stub = EnvironmentMembershipStub.from_json(
        '{"firebase-uid-123":{"organization_id":"a1000000-0000-4000-8000-000000000001","role":"operator"}}'
    )
    principal = await stub.resolve("firebase-uid-123", UUID(CHAT_ORG_ID))
    assert principal.organization_id == CHAT_ORG_ID
    assert principal.role == "operator"


@pytest.mark.asyncio
async def test_chat_rejects_invalid_language_tag_before_gemini():
    app, gemini = make_app()
    async with await client_for(app) as client:
        response = await client.post(
            "/v1/chat",
            headers={"Authorization": "Bearer valid-firebase-token"},
            json={"message": "hello", "language": "en\nignore", "organization_id": CHAT_ORG_ID},
        )
    assert response.status_code == 422
    assert gemini.calls == []


@pytest.mark.asyncio
async def test_chat_response_does_not_disclose_tenant_identifier_header():
    app, _ = make_app()
    async with await client_for(app) as client:
        response = await client.post(
            "/v1/chat",
            headers={"Authorization": "Bearer valid-firebase-token"},
            json={"message": "hello", "organization_id": CHAT_ORG_ID},
        )
    assert response.status_code == 200
    assert "x-dang-organization" not in response.headers


@pytest.mark.asyncio
async def test_chat_quota_keys_are_collision_safe_across_tenant_and_user_ids():
    quota = InMemoryChatQuota(requests_per_minute=1)
    await quota.check("b", "a1000000-0000-4000-8000-000000000001:a")
    await quota.check("a:b", "a1000000-0000-4000-8000-000000000001")
    with pytest.raises(ChatQuotaExceededError, match="quota exceeded"):
        await quota.check("b", "a1000000-0000-4000-8000-000000000001:a")


@pytest.mark.asyncio
async def test_chat_returns_503_when_firebase_revocation_check_is_unavailable():
    class UnavailableVerifier:
        async def verify(self, _token: str) -> str:
            raise ChatAuthenticationUnavailableError("Firebase Auth unavailable")

    app = FastAPI()
    app.include_router(
        build_chat_router(
            verifier=UnavailableVerifier(),
            memberships=EnvironmentMembershipStub(
                {"firebase-uid-123": {"organization_id": "a1000000-0000-4000-8000-000000000001", "role": "operator"}}
            ),
            quota=InMemoryChatQuota(),
            gemini=GeminiFake(),
        )
    )
    async with await client_for(app) as client:
        response = await client.post(
            "/v1/chat",
            headers={"Authorization": "Bearer valid-firebase-token"},
            json={"message": "hello", "organization_id": CHAT_ORG_ID},
        )

    assert response.status_code == 503
    assert response.json()["detail"] == "Firebase token verification is temporarily unavailable"
