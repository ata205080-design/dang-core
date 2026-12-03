from __future__ import annotations

from uuid import UUID

import httpx
import pytest

from dang.integrations.supabase_rest import SupabaseRestClient

USER_ID = UUID("11111111-1111-4111-8111-111111111111")


@pytest.mark.asyncio
async def test_delete_auth_user_uses_service_role_admin_endpoint():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(204, request=request)

    client = SupabaseRestClient(
        project_url="https://example.supabase.co",
        secret_key="server-only-service-role",
        transport=httpx.MockTransport(handler),
    )
    await client.delete_auth_user(USER_ID)
    assert len(seen) == 1
    assert seen[0].method == "DELETE"
    assert seen[0].url.path == f"/auth/v1/admin/users/{USER_ID}"
    assert seen[0].headers["authorization"] == "Bearer server-only-service-role"
    assert seen[0].headers["apikey"] == "server-only-service-role"


@pytest.mark.asyncio
async def test_delete_auth_user_is_idempotent_when_identity_is_already_absent():
    def handler(request):
        return httpx.Response(
            404,
            json={"code": "user_not_found", "message": "User not found"},
            request=request,
        )

    client = SupabaseRestClient(
        project_url="https://example.supabase.co",
        secret_key="server-only-service-role",
        transport=httpx.MockTransport(handler),
    )
    await client.delete_auth_user(USER_ID)


@pytest.mark.asyncio
async def test_delete_auth_user_propagates_non_not_found_errors():
    def handler(request):
        return httpx.Response(503, request=request)

    client = SupabaseRestClient(
        project_url="https://example.supabase.co",
        secret_key="server-only-service-role",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(httpx.HTTPStatusError):
        await client.delete_auth_user(USER_ID)


@pytest.mark.asyncio
async def test_delete_auth_user_rejects_zero_uuid_before_network_call():
    client = SupabaseRestClient(
        project_url="https://example.supabase.co",
        secret_key="server-only-service-role",
        transport=httpx.MockTransport(lambda request: httpx.Response(204, request=request)),
    )
    with pytest.raises(ValueError, match="valid Auth user ID"):
        await client.delete_auth_user(UUID(int=0))



@pytest.mark.asyncio
async def test_delete_auth_user_does_not_treat_unrelated_404_as_success():
    def handler(request):
        return httpx.Response(
            404,
            json={"message": "Not Found"},
            request=request,
        )

    client = SupabaseRestClient(
        project_url="https://example.supabase.co",
        secret_key="server-only-service-role",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(httpx.HTTPStatusError):
        await client.delete_auth_user(USER_ID)


@pytest.mark.asyncio
async def test_delete_auth_user_does_not_treat_unstructured_404_as_success():
    def handler(request):
        return httpx.Response(404, text="route not found", request=request)

    client = SupabaseRestClient(
        project_url="https://example.supabase.co",
        secret_key="server-only-service-role",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(httpx.HTTPStatusError):
        await client.delete_auth_user(USER_ID)


@pytest.mark.asyncio
async def test_new_supabase_secret_key_is_sent_only_as_apikey():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(204, request=request)

    client = SupabaseRestClient(
        project_url="https://example.supabase.co",
        secret_key="sb_secret_test_only_key",
        transport=httpx.MockTransport(handler),
    )
    await client.delete_auth_user(USER_ID)

    assert len(seen) == 1
    assert seen[0].headers["apikey"] == "sb_secret_test_only_key"
    assert "authorization" not in seen[0].headers
