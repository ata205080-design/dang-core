from __future__ import annotations

import httpx
import pytest

from dang.integrations.supabase_rest import SupabaseRestClient


@pytest.mark.asyncio
async def test_active_billing_catalog_uses_fixed_table_and_user_rls_token():
    observed = []

    def handler(request: httpx.Request) -> httpx.Response:
        observed.append(request)
        assert request.method == "GET"
        assert request.url.path == "/rest/v1/billing_plans"
        assert request.url.params["is_active"] == "eq.true"
        assert request.url.params["limit"] == "100"
        assert request.url.params["select"] == (
            "id,code,name,currency,interval,price_minor,"
            "included_usage,features,google_play_product_id"
        )
        assert "organization_id" not in request.url.params
        assert request.headers["Authorization"] == "Bearer verified-user-token"
        assert request.headers["apikey"] == "service-secret"
        return httpx.Response(200, json=[{"code": "pro", "is_active": True}])

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
        transport=httpx.MockTransport(handler),
    )
    rows = await client.select_active_billing_plans(
        access_token="verified-user-token",
    )

    assert rows == [{"code": "pro", "is_active": True}]
    assert len(observed) == 1


@pytest.mark.asyncio
async def test_active_billing_catalog_requires_user_token_before_network_access():
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("No request should be sent without a verified user token")

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(ValueError, match="verified user access token"):
        await client.select_active_billing_plans(access_token="")


@pytest.mark.asyncio
async def test_active_billing_catalog_rejects_oversized_or_invalid_payload():
    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json=[{"id": str(i)} for i in range(101)])
        ),
    )
    with pytest.raises(ValueError, match="invalid or oversized"):
        await client.select_active_billing_plans(access_token="verified-user-token")
