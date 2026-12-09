import json
from uuid import uuid4

import httpx
import pytest

from dang.app import create_app
from dang.integrations.supabase_identity import AuthenticatedOrganizationUser
from dang.providers.contracts import ProviderCapabilities
from dang.providers.gemini import GeminiProvider
from dang.providers.gemini_free_chat import FREE_CHAT_MODEL, GeminiFreeChat, configured_gemini_free_chat
from test_agent_api import IdentityFake, make_client


@pytest.mark.parametrize(("case", "expected"), [
    ("ok", 200), ("unauthenticated", 401), ("viewer", 403), ("wrong-org", 403),
    ("not-enabled", 403), ("no-consent", 422), ("attachments", 422),
    ("model-injection", 422), ("provider-quota", 503),
])
async def test_free_chat_uses_only_text_and_never_falls_back(case, expected):
    org = uuid4()
    calls = []

    def google(request):
        calls.append(request)
        assert request.url.path == f"/v1beta/models/{FREE_CHAT_MODEL}:generateContent"
        assert request.headers["x-goog-api-key"] == "synthetic-test-key"
        data = json.loads(request.content)
        assert data["contents"] == [{"role": "user", "parts": [{"text": "سلام"}]}]
        assert data["generationConfig"]["maxOutputTokens"] == 512
        assert "tools" not in data
        if case == "provider-quota":
            return httpx.Response(429, text="private upstream details")
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "درود"}]}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(google)) as upstream:
        provider = GeminiProvider(model=FREE_CHAT_MODEL, api_key="synthetic-test-key",
                                  capabilities=ProviderCapabilities("gemini", FREE_CHAT_MODEL, False, frozenset()),
                                  client=upstream)
        identity = IdentityFake(AuthenticatedOrganizationUser(
            uuid4(), uuid4() if case == "wrong-org" else org, "viewer" if case == "viewer" else "operator"))
        app = create_app(supabase_client=object(), identity_provider=identity,
            gemini_free_chat=GeminiFreeChat(provider, frozenset({uuid4() if case == "not-enabled" else org})))
        body = {"organization_id": str(org), "message": "سلام", "language": "fa", "consent": "public-text-only-v1"}
        if case == "no-consent":
            del body["consent"]
        if case == "attachments":
            body["attachments"] = []
        if case == "model-injection":
            body["model"] = "gemini-paid"
        async with await make_client(app) as client:
            r = await client.post("/v1/chat/free", json=body,
                headers={} if case == "unauthenticated" else {"Authorization": "Bearer token"})
    assert r.status_code == expected
    assert len(calls) == (1 if case in {"ok", "provider-quota"} else 0)
    assert "private upstream details" not in r.text
    if case == "ok":
        assert r.json() == {"model": FREE_CHAT_MODEL, "text": "درود"}
        assert r.headers["cache-control"] == "no-store"


def test_free_chat_requires_separate_verified_project(monkeypatch):
    monkeypatch.setenv("DANG_FREE_CHAT_ENABLED", "false")
    assert configured_gemini_free_chat() is None
    monkeypatch.setenv("DANG_FREE_CHAT_ENABLED", "true")
    with pytest.raises(RuntimeError, match="verified Free"):
        configured_gemini_free_chat()
    monkeypatch.setenv("DANG_FREE_CHAT_VERIFIED_FREE_PROJECT", "true")
    monkeypatch.setenv("DANG_FREE_CHAT_GEMINI_API_KEY", "fixture-free")
    monkeypatch.setenv("DANG_LLM_GEMINI_API_KEY", "fixture-free")
    with pytest.raises(RuntimeError, match="separate"):
        configured_gemini_free_chat()
    monkeypatch.setenv("DANG_LLM_GEMINI_API_KEY", "fixture-other")
    monkeypatch.setenv("DANG_FREE_CHAT_ORG_ALLOWLIST", str(uuid4()))
    assert configured_gemini_free_chat().provider.capabilities.model_id == FREE_CHAT_MODEL
