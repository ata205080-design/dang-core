from uuid import UUID, uuid4

import httpx
import pytest

from dang.integrations.supabase_rest import SupabaseRestClient


@pytest.mark.asyncio
async def test_auth_delete_treats_explicit_user_not_found_as_idempotent_success():
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "DELETE"
        assert request.url.path.endswith("/auth/v1/admin/users/11111111-1111-4111-8111-111111111111")
        return httpx.Response(
            404,
            json={"code": "user_not_found", "message": "User not found"},
        )

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-role-secret",
        transport=httpx.MockTransport(handler),
    )

    await client.delete_auth_user(
        UUID("11111111-1111-4111-8111-111111111111")
    )


@pytest.mark.asyncio
async def test_auth_delete_does_not_accept_unrelated_404_as_success():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"message": "Not Found"})

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-role-secret",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(httpx.HTTPStatusError):
        await client.delete_auth_user(uuid4())


@pytest.mark.asyncio
async def test_auth_delete_does_not_accept_unstructured_404_as_success():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="route not found")

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-role-secret",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(httpx.HTTPStatusError):
        await client.delete_auth_user(uuid4())


@pytest.mark.asyncio
async def test_auth_delete_accepts_successful_delete_response():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(204)

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-role-secret",
        transport=httpx.MockTransport(handler),
    )

    await client.delete_auth_user(uuid4())
