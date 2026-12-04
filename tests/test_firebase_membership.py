from __future__ import annotations

from uuid import UUID

import httpx
import pytest

from dang.chat.auth import (
    ChatAuthorizationError,
    ChatMembershipUnavailableError,
    SupabaseFirebaseMembershipResolver,
)

ORG_ID = UUID("a1000000-0000-4000-8000-000000000001")
FIREBASE_UID = "firebase-user-001"


class SupabaseRpcFake:
    def __init__(self, rows=None, error=None):
        self.rows = rows if rows is not None else [
            {"organization_id": str(ORG_ID), "role": "operator"}
        ]
        self.error = error
        self.calls = []

    async def rpc(self, function_name, payload):
        self.calls.append((function_name, payload))
        if self.error is not None:
            raise self.error
        return self.rows


@pytest.mark.asyncio
async def test_database_membership_resolver_uses_verified_uid_and_selected_org():
    client = SupabaseRpcFake()
    resolver = SupabaseFirebaseMembershipResolver(client)

    principal = await resolver.resolve(FIREBASE_UID, ORG_ID)

    assert principal.user_id == FIREBASE_UID
    assert principal.organization_id == str(ORG_ID)
    assert principal.role == "operator"
    assert client.calls == [
        (
            "resolve_firebase_chat_membership",
            {
                "p_firebase_uid": FIREBASE_UID,
                "p_organization_id": str(ORG_ID),
            },
        )
    ]


@pytest.mark.asyncio
async def test_database_membership_resolver_denies_missing_or_inactive_membership():
    resolver = SupabaseFirebaseMembershipResolver(SupabaseRpcFake(rows=[]))

    with pytest.raises(ChatAuthorizationError, match="Active organization membership"):
        await resolver.resolve(FIREBASE_UID, ORG_ID)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "rows",
    [
        [{"organization_id": "a1000000-0000-4000-8000-000000000099", "role": "operator"}],
        [{"organization_id": str(ORG_ID), "role": "superadmin"}],
        [{"organization_id": "not-a-uuid", "role": "operator"}],
        [{"organization_id": str(ORG_ID)}],
        [{"organization_id": str(ORG_ID), "role": "operator"}] * 2,
        {"organization_id": str(ORG_ID), "role": "operator"},
    ],
)
async def test_database_membership_resolver_rejects_malformed_or_ambiguous_records(rows):
    resolver = SupabaseFirebaseMembershipResolver(SupabaseRpcFake(rows=rows))

    with pytest.raises((ChatAuthorizationError, ChatMembershipUnavailableError)):
        await resolver.resolve(FIREBASE_UID, ORG_ID)


@pytest.mark.asyncio
async def test_database_membership_resolver_fails_closed_when_supabase_is_unavailable():
    request = httpx.Request("POST", "https://example.supabase.co/rest/v1/rpc/resolve_firebase_chat_membership")
    response = httpx.Response(503, request=request)
    resolver = SupabaseFirebaseMembershipResolver(
        SupabaseRpcFake(error=httpx.HTTPStatusError("database unavailable", request=request, response=response))
    )

    with pytest.raises(ChatMembershipUnavailableError, match="temporarily unavailable"):
        await resolver.resolve(FIREBASE_UID, ORG_ID)


@pytest.mark.asyncio
async def test_database_membership_resolver_rejects_invalid_uid_and_nil_org_without_rpc():
    client = SupabaseRpcFake()
    resolver = SupabaseFirebaseMembershipResolver(client)

    with pytest.raises(ChatAuthorizationError):
        await resolver.resolve(" firebase-user-001 ", ORG_ID)
    with pytest.raises(ChatAuthorizationError):
        await resolver.resolve(FIREBASE_UID, UUID(int=0))

    assert client.calls == []
