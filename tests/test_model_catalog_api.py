from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient

from dang.app import create_app
from dang.integrations.supabase_identity import AuthenticatedOrganizationUser
from dang.providers.contracts import ProviderCapabilities


class IdentityFake:
    def __init__(self, role: str = "manager"):
        self.role = role

    async def authenticate(self, *, access_token: str, organization_id):
        assert access_token == "valid-token"
        return AuthenticatedOrganizationUser(
            user_id=uuid4(),
            organization_id=organization_id,
            role=self.role,
        )


class CatalogServiceFake:
    def __init__(self, **kwargs):
        self.api_key = "test-key"
        self.project_id = "catalog-project"
        self.closed = False

    async def list_catalog(self):
        return {
            "provider": "google",
            "sources": {
                "gemini_developer_api": "available",
                "agent_platform_model_garden": "available",
            },
            "execution_verification": "not_performed",
            "models": [
                {
                    "id": "gemini-3.8-flash",
                    "surface": "gemini_developer_api",
                    "capabilities": ["generate_content", "text_generation"],
                    "execution_eligible": False,
                },
                {
                    "id": "gemini-embedding-2",
                    "surface": "gemini_developer_api",
                    "capabilities": ["embeddings"],
                    "execution_eligible": False,
                },
                {
                    "id": "gemini-3.1-flash-lite",
                    "surface": "gemini_developer_api",
                    "capabilities": ["generate_content", "text_generation"],
                    "execution_eligible": False,
                },
                {
                    "id": "gemini-3.8-live",
                    "surface": "agent_platform_model_garden",
                    "capabilities": [],
                    "execution_eligible": False,
                },
            ],
        }

    async def close(self):
        self.closed = True


def test_catalog_marks_only_configured_text_model_as_executable(monkeypatch):
    monkeypatch.setenv("DANG_AUDIO_ENABLED", "false")
    monkeypatch.setattr("dang.models.api.GoogleModelCatalogService", CatalogServiceFake)
    app = create_app(
        supabase_client=object(),
        identity_provider=IdentityFake(),
    )
    app.state.knowledge_runtime = SimpleNamespace(
        ingestion=SimpleNamespace(
            _embeddings=SimpleNamespace(model="gemini-embedding-2"),
            _language_detector=SimpleNamespace(model="gemini-3.1-flash-lite"),
        )
    )
    app.state.model_router = SimpleNamespace(
        _providers={
            "gemini": SimpleNamespace(
                capabilities=ProviderCapabilities(
                    provider_id="gemini",
                    model_id="gemini-3.8-flash",
                    local=False,
                    supported_tasks=frozenset({"planning", "response"}),
                    supported_languages=frozenset({"en", "fa"}),
                )
            )
        }
    )

    with TestClient(app) as client:
        response = client.get(
            f"/v1/models/catalog?organization_id={uuid4()}",
            headers={"Authorization": "Bearer valid-token"},
        )

    assert response.status_code == 200
    models = response.json()["models"]
    text_model = next(model for model in models if model["id"] == "gemini-3.8-flash")
    embedding_model = next(model for model in models if model["id"] == "gemini-embedding-2")
    language_model = next(model for model in models if model["id"] == "gemini-3.1-flash-lite")
    live_model = next(model for model in models if model["id"] == "gemini-3.8-live")
    assert text_model["execution_eligible"] is True
    assert text_model["registered_execution_tasks"] == ["generate_content"]
    assert embedding_model["execution_eligible"] is True
    assert embedding_model["registered_execution_tasks"] == ["embeddings"]
    assert language_model["execution_eligible"] is True
    assert language_model["registered_execution_tasks"] == ["language_detection"]
    assert live_model["execution_eligible"] is False
    assert live_model["registered_execution_tasks"] == []


def test_catalog_requires_manager_or_higher_role(monkeypatch):
    monkeypatch.setenv("DANG_AUDIO_ENABLED", "false")
    app = create_app(
        supabase_client=object(),
        identity_provider=IdentityFake(role="operator"),
    )

    with TestClient(app) as client:
        response = client.get(
            f"/v1/models/catalog?organization_id={uuid4()}",
            headers={"Authorization": "Bearer valid-token"},
        )

    assert response.status_code == 403
