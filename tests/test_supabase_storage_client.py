import httpx
import pytest

from dang.integrations.supabase_rest import SupabaseRestClient


@pytest.mark.asyncio
async def test_storage_upload_uses_user_token_and_encodes_path_segments():
    observed = []

    def handler(request):
        observed.append(request)
        return httpx.Response(200, json={"Key": "dang-knowledge/org/doc/handbook%20v1.txt"})

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
        transport=httpx.MockTransport(handler),
    )
    await client.upload_storage_object(
        bucket="dang-knowledge",
        object_path="org-id/doc-id/handbook v1.txt",
        content=b"Policy",
        content_type="text/plain",
        access_token="user-token",
    )

    request = observed[0]
    assert request.method == "POST"
    assert request.url.raw_path.endswith(
        b"/storage/v1/object/dang-knowledge/org-id/doc-id/handbook%20v1.txt"
    )
    assert request.headers["Authorization"] == "Bearer user-token"
    assert request.headers["apikey"] == "service-secret"
    assert request.headers["x-upsert"] == "false"
    assert request.content == b"Policy"


@pytest.mark.asyncio
async def test_storage_delete_uses_user_token():
    observed = []

    def handler(request):
        observed.append(request)
        return httpx.Response(200, json={})

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
        transport=httpx.MockTransport(handler),
    )
    await client.delete_storage_object(
        bucket="dang-knowledge",
        object_path="org-id/doc-id/file.txt",
        access_token="user-token",
    )
    assert observed[0].method == "DELETE"
    assert observed[0].headers["Authorization"] == "Bearer user-token"


@pytest.mark.asyncio
async def test_storage_client_rejects_path_traversal():
    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
    )
    with pytest.raises(ValueError, match="Invalid storage object path"):
        await client.delete_storage_object(
            bucket="dang-knowledge",
            object_path="org-id/../secret.txt",
            access_token="user-token",
        )
