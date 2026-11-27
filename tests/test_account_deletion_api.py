from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest

from dang.app import create_app
from dang.integrations.supabase_identity import (
    IdentityAuthenticationError,
    IdentityProviderUnavailableError,
)


class IdentityFake:
    def __init__(self, user_id, error=None):
        self.user_id = user_id
        self.error = error
        self.calls = []

    async def authenticate_user(self, *, access_token):
        self.calls.append(access_token)
        if self.error:
            raise self.error
        return self.user_id


class SupabaseRpcFake:
    def __init__(self, request_result=None, status_result=None, error=None):
        self.request_result = request_result or []
        self.status_result = status_result or []
        self.error = error
        self.calls = []

    async def rpc(self, function_name, payload, *, access_token=None):
        self.calls.append((function_name, payload, access_token))
        if self.error:
            raise self.error
        if function_name == "request_account_deletion":
            return self.request_result
        if function_name == "get_account_deletion_request":
            return self.status_result
        raise AssertionError("Unexpected RPC")


@pytest.mark.asyncio
async def test_account_deletion_request_is_authenticated_and_returns_tracking_id():
    user_id = uuid4()
    request_id = uuid4()
    requested_at = datetime.now(UTC).isoformat()
    identity = IdentityFake(user_id)
    db = SupabaseRpcFake(request_result=[{
        "request_id": str(request_id),
        "status": "requested",
        "requested_at": requested_at,
        "was_existing": False,
    }])
    app = create_app(supabase_client=db, identity_provider=identity)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/privacy/account-deletion",
            headers={"Authorization": "Bearer user-token"},
        )

    assert response.status_code == 202
    assert response.json()["request_id"] == str(request_id)
    assert response.json()["status"] == "requested"
    assert response.json()["already_requested"] is False
    assert identity.calls == ["user-token"]
    assert db.calls == [("request_account_deletion", {}, "user-token")]


@pytest.mark.asyncio
async def test_account_deletion_status_is_user_scoped_and_does_not_require_org_id():
    user_id = uuid4()
    request_id = uuid4()
    requested_at = datetime.now(UTC).isoformat()
    identity = IdentityFake(user_id)
    db = SupabaseRpcFake(status_result=[{
        "request_id": str(request_id),
        "status": "processing",
        "requested_at": requested_at,
        "processed_at": None,
    }])
    app = create_app(supabase_client=db, identity_provider=identity)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/v1/privacy/account-deletion",
            headers={"Authorization": "Bearer user-token"},
        )

    assert response.status_code == 200
    assert response.json()["request"]["request_id"] == str(request_id)
    assert response.json()["request"]["status"] == "processing"
    assert identity.calls == ["user-token"]
    assert db.calls == [("get_account_deletion_request", {}, "user-token")]


@pytest.mark.asyncio
async def test_account_deletion_rejects_invalid_access_token_before_rpc():
    identity = IdentityFake(uuid4(), error=IdentityAuthenticationError("expired"))
    db = SupabaseRpcFake()
    app = create_app(supabase_client=db, identity_provider=identity)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/privacy/account-deletion",
            headers={"Authorization": "Bearer expired-token"},
        )

    assert response.status_code == 401
    assert db.calls == []


@pytest.mark.asyncio
async def test_account_deletion_identity_outage_returns_502_without_database_write():
    identity = IdentityFake(
        uuid4(), error=IdentityProviderUnavailableError("provider offline")
    )
    db = SupabaseRpcFake()
    app = create_app(supabase_client=db, identity_provider=identity)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/privacy/account-deletion",
            headers={"Authorization": "Bearer user-token"},
        )

    assert response.status_code == 502
    assert response.json()["detail"] == "Identity verification is unavailable"
    assert db.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "request_result",
    [
        [{"request_id": "not-a-uuid", "status": "requested",
          "requested_at": datetime.now(UTC).isoformat(), "was_existing": False}],
        [{"request_id": str(uuid4()), "status": "requested",
          "requested_at": "2026-11-27T10:00:00", "was_existing": False}],
        [{"request_id": str(uuid4()), "status": "completed",
          "requested_at": datetime.now(UTC).isoformat(), "was_existing": False}],
        [{"request_id": str(uuid4()), "status": "requested",
          "requested_at": datetime.now(UTC).isoformat(), "was_existing": "false"}],
    ],
)
async def test_account_deletion_request_rejects_malformed_rpc_contract(request_result):
    db = SupabaseRpcFake(request_result=request_result)
    app = create_app(supabase_client=db, identity_provider=IdentityFake(uuid4()))

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/privacy/account-deletion",
            headers={"Authorization": "Bearer user-token"},
        )

    assert response.status_code == 502
    assert response.json()["detail"] == "Privacy service is unavailable"


@pytest.mark.asyncio
async def test_account_deletion_database_outage_returns_502_without_leaking_details():
    response_error = httpx.Response(503, request=httpx.Request("POST", "https://db.test"))
    db = SupabaseRpcFake(error=httpx.HTTPStatusError(
        "sensitive upstream detail", request=response_error.request, response=response_error
    ))
    app = create_app(supabase_client=db, identity_provider=IdentityFake(uuid4()))

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/v1/privacy/account-deletion",
            headers={"Authorization": "Bearer user-token"},
        )

    assert response.status_code == 502
    assert response.json()["detail"] == "Privacy service is unavailable"
    assert "sensitive upstream detail" not in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("state", "processed_at"),
    [
        ("purged", None),
        ("completed", None),
        ("processing", datetime.now(UTC).isoformat()),
    ],
)
async def test_account_deletion_status_rejects_unknown_or_inconsistent_state(state, processed_at):
    db = SupabaseRpcFake(status_result=[{
        "request_id": str(uuid4()),
        "status": state,
        "requested_at": datetime.now(UTC).isoformat(),
        "processed_at": processed_at,
    }])
    app = create_app(supabase_client=db, identity_provider=IdentityFake(uuid4()))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            "/v1/privacy/account-deletion",
            headers={"Authorization": "Bearer user-token"},
        )
    assert response.status_code == 502


@pytest.mark.asyncio
@pytest.mark.parametrize("timestamp", ["2026-11-27T10:00:00", "not-a-timestamp"])
async def test_account_deletion_status_rejects_invalid_or_timezone_naive_timestamps(timestamp):
    db = SupabaseRpcFake(status_result=[{
        "request_id": str(uuid4()),
        "status": "processing",
        "requested_at": timestamp,
        "processed_at": None,
    }])
    app = create_app(supabase_client=db, identity_provider=IdentityFake(uuid4()))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            "/v1/privacy/account-deletion",
            headers={"Authorization": "Bearer user-token"},
        )
    assert response.status_code == 502
