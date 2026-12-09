from uuid import uuid4

import pytest

from dang.app import create_app
from dang.integrations.supabase_identity import AuthenticatedOrganizationUser
from test_agent_api import IdentityFake, make_client


@pytest.mark.parametrize(("role", "same_org", "credentials", "code"), [
    ("operator", True, True, 200),
    ("viewer", True, True, 403),
    ("admin", False, True, 403),
    ("operator", True, False, 401),
])
async def test_mobile_session_never_trusts_client_role(monkeypatch, role, same_org, credentials, code):
    monkeypatch.setenv("DANG_MOBILE_SESSION_ENABLED", "true")
    org, user = uuid4(), uuid4()
    identity = IdentityFake(AuthenticatedOrganizationUser(user, org if same_org else uuid4(), role))
    app = create_app(supabase_client=object(), identity_provider=identity)
    headers = {"Authorization": "Bearer allowed-session"} if credentials else {}
    async with await make_client(app) as client:
        reply = await client.get("/v1/mobile/session", params={"organization_id": str(org), "role": "owner"}, headers=headers)
    assert reply.status_code == code
    if code == 200:
        assert reply.headers["cache-control"] == "no-store"
        assert reply.json() == {"organization_id": str(org), "user_id": str(user), "access_role": "operator", "firebase_link_verified": False}
        assert "allowed-session" not in reply.text


async def test_mobile_session_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("DANG_MOBILE_SESSION_ENABLED", raising=False)
    app = create_app(supabase_client=object())
    async with await make_client(app) as client:
        reply = await client.get("/v1/mobile/session", params={"organization_id": str(uuid4())})
    assert reply.status_code == 404


@pytest.mark.parametrize(("has_token", "supabase_match", "verifier_error", "expected"), [
    (True, True, None, 200),
    (False, True, None, 401),
    (True, False, None, 403),
    (True, True, "revoked", 401),
    (True, True, "down", 503),
])
async def test_linked_mobile_session_requires_both_identities(
    monkeypatch, has_token, supabase_match, verifier_error, expected,
):
    from dang.integrations.mobile_identity_link import InvalidFirebaseSession, MobileLinkUnavailable

    monkeypatch.setenv("DANG_MOBILE_SESSION_ENABLED", "true")
    org, user = uuid4(), uuid4()
    calls = []

    class Verifier:
        async def verify(self, token):
            assert token == "firebase.test"
            if verifier_error == "revoked":
                raise InvalidFirebaseSession
            if verifier_error == "down":
                raise MobileLinkUnavailable
            return "firebase-fixture-uid"

    class Db:
        async def rpc(self, function, payload):
            calls.append((function, payload))
            return str(user if supabase_match else uuid4())

    app = create_app(
        supabase_client=Db(), identity_provider=IdentityFake(AuthenticatedOrganizationUser(user, org, "operator")),
        mobile_link_verifier=Verifier(),
    )
    headers = {"Authorization": "Bearer allowed-session"}
    if has_token:
        headers["X-Firebase-ID-Token"] = "firebase.test"
    async with await make_client(app) as client:
        reply = await client.get("/v1/mobile/session", params={"organization_id": str(org)}, headers=headers)
    assert reply.status_code == expected
    assert len(calls) == int(has_token and verifier_error is None)
    if expected == 200:
        assert reply.json()["firebase_link_verified"] is True
        assert calls == [("resolve_firebase_supabase_user_id", {"p_firebase_uid": "firebase-fixture-uid"})]
    assert "firebase.test" not in reply.text
