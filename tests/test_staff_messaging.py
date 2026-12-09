from datetime import datetime, timezone
from uuid import uuid4

import pytest

from dang.app import create_app
from dang.integrations.supabase_identity import AuthenticatedOrganizationUser
from test_agent_api import IdentityFake, make_client


class MessageDb:
    def __init__(self, row):
        self.row = row
        self.calls = []

    async def rpc(self, function, payload):
        self.calls.append((function, payload))
        return self.row if function == "dang_send_staff_dm" else [self.row]


def row_for(org, sender, recipient):
    return {"id": str(uuid4()), "organization_id": str(org), "sender_id": str(sender),
            "recipient_id": str(recipient), "body": "سلام", "created_at": datetime.now(timezone.utc).isoformat()}


async def test_staff_send_uses_verified_actor_and_reads_own_messages(monkeypatch):
    monkeypatch.setenv("DANG_STAFF_MESSAGING_ENABLED", "true")
    org, sender, recipient, request_id = [uuid4() for _ in range(4)]
    db = MessageDb(row_for(org, sender, recipient))
    app = create_app(supabase_client=db, identity_provider=IdentityFake(
        AuthenticatedOrganizationUser(sender, org, "operator"),
    ))
    headers = {"Authorization": "Bearer token"}
    content = {"organization_id": str(org), "recipient_id": str(recipient),
               "request_id": str(request_id), "body": "سلام"}
    async with await make_client(app) as client:
        sent = await client.post("/v1/staff/messages", headers=headers, json=content)
        assert sent.status_code == 201 and sent.headers["cache-control"] == "no-store"
        page = await client.get("/v1/staff/messages", headers=headers, params={
            "organization_id": str(org), "peer_id": str(recipient), "limit": 1,
        })
        assert page.status_code == 200 and page.json()["next_before"] == db.row["id"]
        assert page.json()["messages"][0]["body"] == "سلام"
        spoof = await client.post("/v1/staff/messages", headers=headers, json={**content, "sender_id": str(recipient)})
        assert spoof.status_code == 422
    assert db.calls[0][1]["p_sender"] == db.calls[1][1]["p_actor"] == str(sender)
    assert len(db.calls) == 2


@pytest.mark.parametrize(("role", "token", "expected"), [("viewer", "token", 403), ("operator", None, 401)])
async def test_messaging_rejects_non_staff_before_data_access(monkeypatch, role, token, expected):
    monkeypatch.setenv("DANG_STAFF_MESSAGING_ENABLED", "true")
    org = uuid4()
    db = MessageDb(None)
    app = create_app(supabase_client=db, identity_provider=IdentityFake(
        AuthenticatedOrganizationUser(uuid4(), org, role),
    ))
    async with await make_client(app) as client:
        reply = await client.get("/v1/staff/messages", params={"organization_id": str(org)},
                                 headers={"Authorization": f"Bearer {token}"} if token else {})
    assert reply.status_code == expected
    assert db.calls == []


async def test_unrelated_database_reply_is_not_returned(monkeypatch):
    monkeypatch.setenv("DANG_STAFF_MESSAGING_ENABLED", "true")
    org, actor = uuid4(), uuid4()
    db = MessageDb(row_for(org, uuid4(), uuid4()))
    app = create_app(supabase_client=db, identity_provider=IdentityFake(
        AuthenticatedOrganizationUser(actor, org, "admin"),
    ))
    async with await make_client(app) as client:
        result = await client.get("/v1/staff/messages", params={"organization_id": str(org)},
                                  headers={"Authorization": "Bearer token"})
    assert result.status_code == 503
    assert "سلام" not in result.text


async def test_staff_inbox_and_acknowledgment_use_verified_actor(monkeypatch):
    monkeypatch.setenv("DANG_STAFF_MESSAGING_ENABLED", "true")
    org, actor, buddy, message = [uuid4() for _ in range(4)]
    calls = []

    class InboxDb:
        async def rpc(self, function, payload):
            calls.append((function, payload))
            if function == "dang_staff_dm_inbox":
                return {"contacts": [{"user_id": str(buddy), "display_name": "همکار"}], "unread_count": 1}
            return payload["p_message"] == str(message)

    app = create_app(supabase_client=InboxDb(), identity_provider=IdentityFake(
        AuthenticatedOrganizationUser(actor, org, "operator"),
    ))
    headers, params = {"Authorization": "Bearer token"}, {"organization_id": str(org)}
    async with await make_client(app) as client:
        inbox = await client.get("/v1/staff/messages/inbox", headers=headers, params=params)
        assert inbox.status_code == 200 and inbox.json()["unread_count"] == 1
        assert inbox.json()["user_id"] == str(actor)
        assert inbox.json()["contacts"][0]["user_id"] == str(buddy)
        assert (await client.post(f"/v1/staff/messages/{message}/read", params=params, headers=headers)).status_code == 204
        assert (await client.post(f"/v1/staff/messages/{uuid4()}/read", params=params, headers=headers)).status_code == 404
    assert all(payload["p_actor"] == str(actor) for _, payload in calls)
