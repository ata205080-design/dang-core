from uuid import uuid4

import httpx
import pytest

from dang.integrations.supabase_identity import (
    IdentityAuthenticationError,
    IdentityAuthorizationError,
    SupabaseIdentityProvider,
)
from dang.integrations.supabase_rest import SupabaseRestClient


@pytest.mark.asyncio
async def test_identity_provider_verifies_auth_user_and_active_tenant_membership():
    user_id, organization_id = uuid4(), uuid4()
    observed = []

    def handler(request):
        observed.append(request)
        if request.url.path == "/auth/v1/user":
            return httpx.Response(200, json={"id": str(user_id)})
        return httpx.Response(
            200,
            json=[{
                "organization_id": str(organization_id),
                "user_id": str(user_id),
                "role": "manager",
                "status": "active",
            }],
        )

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
        transport=httpx.MockTransport(handler),
    )
    identity = await SupabaseIdentityProvider(client).authenticate(
        access_token="user-access-token",
        organization_id=organization_id,
    )
    assert identity.user_id == user_id
    assert identity.organization_id == organization_id
    assert identity.role == "manager"
    assert observed[0].headers["Authorization"] == "Bearer user-access-token"
    assert observed[1].headers["Authorization"] == "Bearer user-access-token"
    assert observed[1].url.params["status"] == "eq.active"


@pytest.mark.asyncio
async def test_identity_provider_rejects_invalid_token():
    def handler(request):
        return httpx.Response(401, json={"message": "invalid token"})

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(IdentityAuthenticationError):
        await SupabaseIdentityProvider(client).authenticate(
            access_token="expired-token",
            organization_id=uuid4(),
        )


@pytest.mark.asyncio
async def test_identity_provider_rejects_missing_or_inactive_membership():
    user_id = uuid4()

    def handler(request):
        if request.url.path == "/auth/v1/user":
            return httpx.Response(200, json={"id": str(user_id)})
        return httpx.Response(200, json=[])

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(IdentityAuthorizationError):
        await SupabaseIdentityProvider(client).authenticate(
            access_token="valid-token",
            organization_id=uuid4(),
        )



@pytest.mark.asyncio
async def test_worker_membership_resolution_uses_service_role_and_current_database_role():
    user_id, organization_id = uuid4(), uuid4()
    observed = []

    def handler(request):
        observed.append(request)
        assert request.url.path == "/rest/v1/organization_members"
        return httpx.Response(200, json=[{
            "organization_id": str(organization_id),
            "user_id": str(user_id),
            "role": "operator",
            "status": "active",
        }])

    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
        transport=httpx.MockTransport(handler),
    )
    identity = await SupabaseIdentityProvider(client).resolve_active_membership(
        organization_id=organization_id,
        user_id=user_id,
    )

    assert identity.user_id == user_id
    assert identity.organization_id == organization_id
    assert identity.role == "operator"
    assert observed[0].headers["Authorization"] == "Bearer service-secret"
    assert observed[0].url.params["organization_id"] == f"eq.{organization_id}"
    assert observed[0].url.params["user_id"] == f"eq.{user_id}"
    assert observed[0].url.params["status"] == "eq.active"


@pytest.mark.asyncio
async def test_worker_membership_resolution_rejects_missing_membership():
    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=[])),
    )
    with pytest.raises(IdentityAuthorizationError):
        await SupabaseIdentityProvider(client).resolve_active_membership(
            organization_id=uuid4(),
            user_id=uuid4(),
        )


@pytest.mark.asyncio
async def test_worker_membership_resolution_rejects_unknown_role():
    user_id, organization_id = uuid4(), uuid4()
    client = SupabaseRestClient(
        project_url="https://project.supabase.co",
        secret_key="service-secret",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=[{
            "organization_id": str(organization_id),
            "user_id": str(user_id),
            "role": "superuser",
            "status": "active",
        }])),
    )
    with pytest.raises(IdentityAuthorizationError):
        await SupabaseIdentityProvider(client).resolve_active_membership(
            organization_id=organization_id,
            user_id=user_id,
        )
