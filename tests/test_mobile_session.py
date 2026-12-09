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
        assert reply.json() == {"organization_id": str(org), "user_id": str(user), "access_role": "operator"}
        assert "allowed-session" not in reply.text


async def test_mobile_session_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("DANG_MOBILE_SESSION_ENABLED", raising=False)
    app = create_app(supabase_client=object())
    async with await make_client(app) as client:
        reply = await client.get("/v1/mobile/session", params={"organization_id": str(uuid4())})
    assert reply.status_code == 404
