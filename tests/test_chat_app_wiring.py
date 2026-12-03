from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from dang.app import create_app
from dang.core.config import Settings


def test_firebase_gemini_chat_route_is_not_mounted_without_credentials(monkeypatch):
    monkeypatch.setattr("dang.app.get_settings", lambda: Settings())

    application = create_app(supabase_client=object())

    assert not any(getattr(route, "path", None) == "/v1/chat" for route in application.routes)


def test_firebase_gemini_chat_route_is_mounted_with_server_configuration(monkeypatch):
    monkeypatch.setattr(
        "dang.app.get_settings",
        lambda: Settings(
            dang_firebase_project_id="dang-test-firebase",
            dang_llm_gemini_api_key="server-only-test-key",
            dang_chat_memberships_json=(
                '{"firebase-test-uid":{"organization_id":"org-test","role":"operator"}}'
            ),
        ),
    )

    application = create_app(supabase_client=object())

    assert any(getattr(route, "path", None) == "/v1/chat" for route in application.routes)
    with TestClient(application) as client:
        response = client.post("/v1/chat", json={"message": "hello"})

    assert response.status_code == 401
    assert response.json()["detail"] == "Bearer Firebase ID token required"


def test_firebase_gemini_chat_rejects_invalid_membership_configuration_at_startup(monkeypatch):
    monkeypatch.setattr(
        "dang.app.get_settings",
        lambda: Settings(
            dang_firebase_project_id="dang-test-firebase",
            dang_llm_gemini_api_key="server-only-test-key",
            dang_chat_memberships_json='{"broken":',
        ),
    )

    with pytest.raises(RuntimeError, match="DANG_CHAT_MEMBERSHIPS_JSON is invalid"):
        create_app(supabase_client=object())
