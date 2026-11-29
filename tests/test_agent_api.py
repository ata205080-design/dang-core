from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI

from dang.app import create_app
from dang.integrations.supabase_identity import (
    AuthenticatedOrganizationUser,
    IdentityAuthenticationError,
    IdentityAuthorizationError,
)


class IdentityFake:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    async def authenticate(self, *, access_token, organization_id):
        self.calls.append((access_token, organization_id))
        if self.error:
            raise self.error
        return self.result


class AgentCoreFake:
    def __init__(self, approval_id=None):
        self.calls = []
        self.approval_id = approval_id

    async def handle(self, **kwargs):
        self.calls.append(kwargs)

        class Plan:
            plan_id = uuid4()

        class Guardrails:
            status = "allowed"

        class Result:
            status = "completed"
            plan = Plan()
            guardrails = Guardrails()
            response = "Done"
            error_code = None

        result = Result()
        result.approval_id = self.approval_id
        return result


async def make_client(app: FastAPI):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    )


@pytest.mark.asyncio
async def test_agent_endpoint_uses_verified_identity_not_caller_supplied_role():
    organization_id, user_id = uuid4(), uuid4()
    identity = IdentityFake(
        AuthenticatedOrganizationUser(
            user_id=user_id,
            organization_id=organization_id,
            role="manager",
        )
    )
    core = AgentCoreFake()
    app = create_app(
        supabase_client=object(),
        agent_core=core,
        identity_provider=identity,
    )
    async with await make_client(app) as client:
        response = await client.post(
            "/v1/agent/run",
            headers={"Authorization": "Bearer verified-token"},
            json={
                "organization_id": str(organization_id),
                "message": "Find the HR policy",
                "language": "fa",
            },
        )
    assert response.status_code == 200
    assert response.json()["status"] == "completed"
    assert identity.calls == [("verified-token", organization_id)]
    trusted = core.calls[0]["context"]
    assert trusted.user_id == user_id
    assert trusted.organization_id == organization_id
    assert trusted.role == "manager"
    assert core.calls[0]["access_token"] == "verified-token"


@pytest.mark.asyncio
async def test_agent_endpoint_rejects_identity_provider_organization_mismatch():
    requested_organization_id, returned_organization_id = uuid4(), uuid4()
    identity = IdentityFake(
        AuthenticatedOrganizationUser(
            user_id=uuid4(),
            organization_id=returned_organization_id,
            role="manager",
        )
    )
    core = AgentCoreFake()
    app = create_app(
        supabase_client=object(),
        agent_core=core,
        identity_provider=identity,
    )
    async with await make_client(app) as client:
        response = await client.post(
            "/v1/agent/run",
            headers={"Authorization": "Bearer verified-token"},
            json={
                "organization_id": str(requested_organization_id),
                "message": "Read private company data",
            },
        )

    assert response.status_code == 403
    assert core.calls == []


@pytest.mark.asyncio
async def test_agent_endpoint_rejects_invalid_token_and_missing_membership():
    organization_id = uuid4()
    for error, expected_status in (
        (IdentityAuthenticationError("invalid"), 401),
        (IdentityAuthorizationError("not a member"), 403),
    ):
        identity = IdentityFake(error=error)
        core = AgentCoreFake()
        app = create_app(
            supabase_client=object(),
            agent_core=core,
            identity_provider=identity,
        )
        async with await make_client(app) as client:
            response = await client.post(
                "/v1/agent/run",
                headers={"Authorization": "Bearer invalid-token"},
                json={
                    "organization_id": str(organization_id),
                    "message": "Do something",
                },
            )
        assert response.status_code == expected_status
        assert core.calls == []


@pytest.mark.asyncio
async def test_agent_endpoint_requires_bearer_and_configured_core():
    app = create_app(supabase_client=object(), agent_core=AgentCoreFake())
    async with await make_client(app) as client:
        response = await client.post(
            "/v1/agent/run",
            json={"organization_id": str(uuid4()), "message": "Do something"},
        )
    assert response.status_code == 401

    unconfigured = create_app(supabase_client=object())
    async with await make_client(unconfigured) as client:
        response = await client.post(
            "/v1/agent/run",
            headers={"Authorization": "Bearer token"},
            json={"organization_id": str(uuid4()), "message": "Do something"},
        )
    assert response.status_code == 503


@pytest.mark.asyncio
async def test_agent_endpoint_rejects_untrusted_extra_fields():
    app = create_app(
        supabase_client=object(),
        agent_core=AgentCoreFake(),
        identity_provider=IdentityFake(
            AuthenticatedOrganizationUser(
                user_id=uuid4(),
                organization_id=uuid4(),
                role="manager",
            )
        ),
    )
    async with await make_client(app) as client:
        response = await client.post(
            "/v1/agent/run",
            headers={"Authorization": "Bearer token"},
            json={
                "organization_id": str(uuid4()),
                "message": "Do something",
                "role": "owner",
                "permissions": ["*"],
            },
        )
    assert response.status_code == 422



@pytest.mark.asyncio
async def test_agent_endpoint_defaults_to_automatic_language_without_allowlist():
    organization_id, user_id = uuid4(), uuid4()
    identity = IdentityFake(
        AuthenticatedOrganizationUser(
            user_id=user_id,
            organization_id=organization_id,
            role="manager",
        )
    )
    core = AgentCoreFake()
    app = create_app(
        supabase_client=object(),
        agent_core=core,
        identity_provider=identity,
    )
    async with await make_client(app) as client:
        response = await client.post(
            "/v1/agent/run",
            headers={"Authorization": "Bearer verified-token"},
            json={
                "organization_id": str(organization_id),
                "message": "在庫の数量を確認してください",
            },
        )
    assert response.status_code == 200
    assert core.calls[0]["language"] == "auto"


def test_active_api_surface_excludes_legacy_audio_routes():
    app = create_app(supabase_client=object())
    paths = {route.path for route in app.routes}

    assert "/v1/audio/transcriptions" not in paths
    assert "/v1/audio/understanding" not in paths
    assert "/v1/audio/speech" not in paths
    assert "/v1/agent/run" in paths



@pytest.mark.asyncio
async def test_agent_endpoint_exposes_approval_id_for_pending_approval():
    organization_id, user_id, approval_id = uuid4(), uuid4(), uuid4()
    identity = IdentityFake(
        AuthenticatedOrganizationUser(
            user_id=user_id,
            organization_id=organization_id,
            role="manager",
        )
    )
    core = AgentCoreFake(approval_id=approval_id)
    app = create_app(
        supabase_client=object(),
        agent_core=core,
        identity_provider=identity,
    )
    async with await make_client(app) as client:
        response = await client.post(
            "/v1/agent/run",
            headers={"Authorization": "Bearer verified-token"},
            json={
                "organization_id": str(organization_id),
                "message": "Adjust inventory",
                "language": "en",
            },
        )

    assert response.status_code == 200
    assert response.json()["approval_id"] == str(approval_id)
