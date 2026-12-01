from uuid import uuid4

import httpx
import pytest

from dang.app import create_app
from dang.billing.google_play import google_play_obfuscated_account_id
from dang.integrations.supabase_identity import AuthenticatedOrganizationUser


class IdentityFake:
    def __init__(self, organization_id):
        self.organization_id = organization_id

    async def authenticate(self, *, access_token, organization_id):
        assert access_token == "user-token"
        assert organization_id == self.organization_id
        return AuthenticatedOrganizationUser(
            user_id=uuid4(), organization_id=self.organization_id, role="owner"
        )


@pytest.mark.asyncio
async def test_google_play_account_binding_is_authenticated_and_tenant_scoped():
    organization_id = uuid4()
    app = create_app(
        supabase_client=object(),
        identity_provider=IdentityFake(organization_id),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            f"/v1/billing/google-play/account-binding/{organization_id}",
            headers={"Authorization": "Bearer user-token"},
        )

    assert response.status_code == 200
    assert response.json() == {
        "organization_id": str(organization_id),
        "obfuscated_account_id": google_play_obfuscated_account_id(organization_id),
    }
