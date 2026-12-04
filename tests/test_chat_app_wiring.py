from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from dang.app import create_app
from dang.chat.auth import SupabaseFirebaseMembershipResolver
from dang.core.config import Settings


def test_firebase_gemini_chat_route_is_not_mounted_without_credentials(monkeypatch):
    monkeypatch.setattr("dang.app.get_settings", lambda: Settings())

    application = create_app(supabase_client=object())

    with TestClient(application) as client:
        response = client.post(
            "/v1/chat",
            json={
                "message": "hello",
                "organization_id": "a1000000-0000-4000-8000-000000000001",
            },
        )

    assert response.status_code == 404


def test_firebase_gemini_chat_route_is_mounted_with_server_configuration(monkeypatch):
    settings = Settings()
    settings.dang_firebase_project_id = "dang-test-firebase"
    settings.dang_llm_gemini_api_key = SecretStr("server-only-test-key")
    settings.dang_chat_allow_environment_memberships = True
    settings.dang_environment = "test"
    settings.dang_chat_memberships_json = (
        '{"firebase-test-uid":{"organization_id":"a1000000-0000-4000-8000-000000000001","role":"operator"}}'
    )
    settings.dang_chat_allow_in_memory_quota = True
    monkeypatch.setattr("dang.app.get_settings", lambda: settings)

    assert settings.dang_firebase_project_id
    assert settings.dang_llm_gemini_api_key.get_secret_value()
    application = create_app(supabase_client=object())

    assert application.state.settings.dang_firebase_project_id == "dang-test-firebase"
    assert (
        application.state.settings.dang_llm_gemini_api_key.get_secret_value()
        == "server-only-test-key"
    )
    with TestClient(application) as client:
        response = client.post(
            "/v1/chat",
            json={
                "message": "hello",
                "organization_id": "a1000000-0000-4000-8000-000000000001",
            },
        )

    assert response.status_code == 401
    assert response.json()["detail"] == "Bearer Firebase ID token required"



def test_firebase_gemini_chat_rejects_environment_membership_stub_in_production(monkeypatch):
    settings = Settings()
    settings.dang_firebase_project_id = "dang-test-firebase"
    settings.dang_llm_gemini_api_key = SecretStr("server-only-test-key")
    settings.dang_chat_allow_environment_memberships = True
    settings.dang_environment = "production"
    settings.dang_chat_allow_in_memory_quota = True
    monkeypatch.setattr("dang.app.get_settings", lambda: settings)

    with pytest.raises(RuntimeError, match="only when DANG_ENVIRONMENT is development or test"):
        create_app(supabase_client=object())

def test_firebase_gemini_chat_rejects_invalid_membership_configuration_at_startup(monkeypatch):
    settings = Settings()
    settings.dang_firebase_project_id = "dang-test-firebase"
    settings.dang_llm_gemini_api_key = SecretStr("server-only-test-key")
    settings.dang_chat_allow_environment_memberships = True
    settings.dang_environment = "test"
    settings.dang_chat_memberships_json = '{"broken":'
    settings.dang_chat_allow_in_memory_quota = True
    monkeypatch.setattr("dang.app.get_settings", lambda: settings)

    with pytest.raises(RuntimeError, match="DANG_CHAT_MEMBERSHIPS_JSON is invalid"):
        create_app(supabase_client=object())



def test_firebase_gemini_chat_fails_closed_without_distributed_quota_or_dev_opt_in(monkeypatch):
    settings = Settings()
    settings.dang_firebase_project_id = "dang-test-firebase"
    settings.dang_llm_gemini_api_key = SecretStr("server-only-test-key")
    settings.dang_chat_allow_environment_memberships = True
    settings.dang_environment = "test"
    settings.dang_chat_memberships_json = (
        '{"firebase-test-uid":{"organization_id":"a1000000-0000-4000-8000-000000000001","role":"operator"}}'
    )
    monkeypatch.setattr("dang.app.get_settings", lambda: settings)

    with pytest.raises(RuntimeError, match="DANG_CHAT_QUOTA_REDIS_URL must be configured"):
        create_app(supabase_client=object())


def test_firebase_gemini_chat_uses_and_closes_redis_quota_client(monkeypatch):
    settings = Settings()
    settings.dang_firebase_project_id = "dang-test-firebase"
    settings.dang_llm_gemini_api_key = SecretStr("server-only-test-key")
    settings.dang_chat_allow_environment_memberships = True
    settings.dang_environment = "test"
    settings.dang_chat_memberships_json = (
        '{"firebase-test-uid":{"organization_id":"a1000000-0000-4000-8000-000000000001","role":"operator"}}'
    )
    settings.dang_chat_quota_redis_url = SecretStr("redis://redis.example:6379/2")
    monkeypatch.setattr("dang.app.get_settings", lambda: settings)

    class RedisFake:
        closed = False

        async def aclose(self):
            self.closed = True

    redis_client = RedisFake()

    class RedisFactory:
        @staticmethod
        def from_url(
            url,
            *,
            decode_responses,
            socket_connect_timeout,
            socket_timeout,
            health_check_interval,
        ):
            assert url == "redis://redis.example:6379/2"
            assert decode_responses is True
            assert socket_connect_timeout == 2
            assert socket_timeout == 2
            assert health_check_interval == 30
            return redis_client

    monkeypatch.setattr("dang.app.Redis", RedisFactory)
    application = create_app(supabase_client=object())

    with TestClient(application) as client:
        response = client.post(
            "/v1/chat",
            json={
                "message": "hello",
                "organization_id": "a1000000-0000-4000-8000-000000000001",
            },
        )

    assert response.status_code == 401
    assert redis_client.closed is True


def test_firebase_gemini_chat_uses_database_membership_resolver_by_default(monkeypatch):
    settings = Settings()
    settings.dang_firebase_project_id = "dang-test-firebase"
    settings.dang_llm_gemini_api_key = SecretStr("server-only-test-key")
    settings.dang_chat_allow_in_memory_quota = True
    monkeypatch.setattr("dang.app.get_settings", lambda: settings)

    application = create_app(supabase_client=object())

    assert isinstance(
        application.state.chat_membership_resolver,
        SupabaseFirebaseMembershipResolver,
    )
    with TestClient(application) as client:
        response = client.post(
            "/v1/chat",
            json={
                "message": "hello",
                "organization_id": "a1000000-0000-4000-8000-000000000001",
            },
        )
    assert response.status_code == 401


def test_firebase_membership_lifecycle_routes_mount_without_gemini_chat_key(monkeypatch):
    settings = Settings()
    settings.dang_firebase_project_id = "dang-test-firebase"
    monkeypatch.setattr("dang.app.get_settings", lambda: settings)

    application = create_app(supabase_client=object())
    assert "/v1/identity/link/status" in application.openapi()["paths"]
    assert "/v1/organizations/{organization_id}/membership-audit" in application.openapi()["paths"]
    assert "/v1/organizations/{organization_id}/members" in application.openapi()["paths"]
    assert "get" in application.openapi()["paths"]["/v1/organizations/{organization_id}/invites"]
    assert any(
        middleware.cls.__name__ == "FirebaseLinkedSessionMiddleware"
        for middleware in application.user_middleware
    )
    with TestClient(application) as client:
        challenge_response = client.post("/v1/identity/link/challenges")
        member_response = client.post(
            "/v1/organizations/a1000000-0000-4000-8000-000000000001/members",
            json={"firebase_uid": "target-uid", "role": "viewer"},
        )
        chat_response = client.post(
            "/v1/chat",
            json={
                "message": "hello",
                "organization_id": "a1000000-0000-4000-8000-000000000001",
            },
        )

    assert challenge_response.status_code == 401
    assert member_response.status_code == 401
    assert chat_response.status_code == 404


def test_firebase_linked_session_rollout_setting_is_wired_to_middleware(monkeypatch):
    settings = Settings()
    settings.dang_firebase_project_id = "dang-test-firebase"
    settings.dang_firebase_linked_session_required = True
    monkeypatch.setattr("dang.app.get_settings", lambda: settings)

    application = create_app(supabase_client=object())

    with TestClient(application) as client:
        response = client.get(
            "/legacy-protected-test",
            headers={"Authorization": "Bearer legacy-supabase-token"},
        )

    assert response.status_code == 401
    assert response.json()["detail"] == "A linked Firebase ID token is required"
