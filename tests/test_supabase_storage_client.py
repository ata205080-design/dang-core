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


@pytest.mark.asyncio
async def test_storage_download_uses_service_role_and_enforces_byte_limit():
    observed = []

    def handler(request):
        observed.append(request)
        return httpx.Response(200, content=b"private document")

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
        transport=httpx.MockTransport(handler),
    )
    content = await client.download_storage_object(
        bucket="dang-knowledge",
        object_path="org-id/doc-id/file.txt",
        max_bytes=32,
    )
    assert content == b"private document"
    assert observed[0].method == "GET"
    assert observed[0].headers["Authorization"] == "Bearer service-secret"
    assert observed[0].headers["apikey"] == "service-secret"
    assert observed[0].url.raw_path.endswith(
        b"/storage/v1/object/dang-knowledge/org-id/doc-id/file.txt"
    )


@pytest.mark.asyncio
async def test_storage_download_rejects_declared_oversized_object():
    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                headers={"Content-Length": "100"},
                content=b"x",
            )
        ),
    )
    with pytest.raises(ValueError, match="exceeds the configured download limit"):
        await client.download_storage_object(
            bucket="dang-knowledge",
            object_path="org-id/doc-id/file.txt",
            max_bytes=10,
        )


@pytest.mark.asyncio
async def test_storage_download_rejects_streamed_oversized_object():
    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=b"x" * 11)
        ),
    )
    with pytest.raises(ValueError, match="exceeds the configured download limit"):
        await client.download_storage_object(
            bucket="dang-knowledge",
            object_path="org-id/doc-id/file.txt",
            max_bytes=10,
        )


@pytest.mark.asyncio
async def test_storage_download_rejects_path_traversal():
    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
    )
    with pytest.raises(ValueError, match="Invalid storage object path"):
        await client.download_storage_object(
            bucket="dang-knowledge",
            object_path="org-id/../secret.txt",
        )
