from uuid import uuid4

import httpx
import pytest

from dang.app import create_app
from dang.integrations.supabase_identity import AuthenticatedOrganizationUser
from dang.providers.gemini_catalog import CatalogUnavailable, GeminiCatalog
from test_agent_api import IdentityFake, make_client


async def test_catalog_paginates_filters_and_caches_without_generating():
    calls = []

    def provider(request):
        calls.append(request)
        assert request.method == "GET"
        assert request.url.host == "generativelanguage.googleapis.com"
        assert request.url.path == "/v1beta/models"
        assert request.headers["x-goog-api-key"] == "private-key"
        assert "private-key" not in str(request.url)
        if "pageToken" not in request.url.params:
            return httpx.Response(200, json={
                "models": [
                    {"name": "models/gemini-future-live", "supportedGenerationMethods": ["bidiGenerateContent"]},
                    {"name": "models/gemma-3"}, {"name": "models/gemini-../invalid"},
                ],
                "nextPageToken": "reserved+token/=",
            })
        assert request.url.params["pageToken"] == "reserved+token/="
        return httpx.Response(200, json={
            "models": [
                {"name": "models/gemini-future-embedding", "supportedGenerationMethods": ["embedContent"]},
                {"name": "models/gemini-future-text", "supportedGenerationMethods": ["generateContent"]},
            ]
        })

    catalog = GeminiCatalog(api_key="private-key", default_model="gemini-existing", transport=httpx.MockTransport(provider))
    result = await catalog.list_models()
    assert await catalog.list_models() is result
    assert len(calls) == 2
    assert result.configured_default_model == "gemini-existing"
    assert {m.model_id: m.supported_generation_methods for m in result.models} == {
        "gemini-future-live": ("bidiGenerateContent",),
        "gemini-future-text": ("generateContent",),
        "gemini-future-embedding": ("embedContent",),
    }


@pytest.mark.parametrize("kind", ["repeat", "redirect", "upstream-error"])
async def test_catalog_refuses_partial_results_and_throttles_failures(kind):
    calls = []

    def provider(request):
        calls.append(request)
        if kind == "repeat":
            return httpx.Response(200, json={"nextPageToken": "same"})
        if kind == "redirect":
            return httpx.Response(302, headers={"Location": "https://other.invalid"})
        return httpx.Response(403, text="provider-detail")

    catalog = GeminiCatalog(api_key="private-key", transport=httpx.MockTransport(provider))
    for _ in range(2):
        with pytest.raises(CatalogUnavailable, match="temporarily unavailable"):
            await catalog.list_models()
    assert len(calls) == (2 if kind == "repeat" else 1)


@pytest.mark.parametrize(("role", "token", "same_org", "expected"), [
    ("operator", "token", True, 200),
    ("operator", None, True, 401),
    ("operator", "token", False, 403),
    ("viewer", "token", True, 403),
])
async def test_catalog_api_requires_verified_org_role(role, token, same_org, expected):
    calls = []

    def provider(request):
        calls.append(request)
        return httpx.Response(200, json={"models": [{"name": "models/gemini-catalog-only"}]})

    org = uuid4()
    identity = IdentityFake(AuthenticatedOrganizationUser(uuid4(), org if same_org else uuid4(), role))
    catalog = GeminiCatalog(api_key="private-key", transport=httpx.MockTransport(provider))
    app = create_app(supabase_client=object(), identity_provider=identity, gemini_catalog=catalog)
    async with await make_client(app) as client:
        response = await client.get(
            "/v1/models/gemini", params={"organization_id": str(org)},
            headers={"Authorization": f"Bearer {token}"} if token else {},
        )
    assert response.status_code == expected
    assert bool(calls) is (expected == 200)
    if expected == 200:
        assert response.json()["models"][0]["model_id"] == "gemini-catalog-only"
        assert response.headers["cache-control"] == "no-store"
        assert "private-key" not in response.text


async def test_disabled_catalog_is_not_mounted(monkeypatch):
    monkeypatch.delenv("DANG_GEMINI_CATALOG_ENABLED", raising=False)
    org = uuid4()
    identity = IdentityFake(AuthenticatedOrganizationUser(uuid4(), org, "operator"))
    app = create_app(supabase_client=object(), identity_provider=identity)
    async with await make_client(app) as client:
        response = await client.get(
            "/v1/models/gemini", params={"organization_id": str(org)},
            headers={"Authorization": "Bearer token"},
        )
    assert response.status_code == 404


@pytest.mark.parametrize(("mode", "model"), [
    ("conversation", "gemini-4-live"),
    ("conversation_3_8", "gemini-3.8-live"),
])
def test_live_conversation_setup_does_not_change_default_or_enable_tools(mode, model):
    from dang.audio.gemini_live import GeminiLiveSetup

    assert GeminiLiveSetup(mode).upstream_setup() == {
        "setup": {
            "model": "models/" + model,
            "generationConfig": {"responseModalities": ["AUDIO"]},
        },
    }


@pytest.mark.parametrize("language", ["fa", "en", "ar", "tr"])
def test_live_translate_uses_its_own_model_and_output_language(language):
    from dang.audio.gemini_live import GeminiLiveSetup

    setup = GeminiLiveSetup("translation", language).upstream_setup()["setup"]
    assert setup["model"] == "models/gemini-4-live-translate"
    assert setup["generationConfig"]["translationConfig"] == {
        "targetLanguageCode": language,
        "echoTargetLanguage": False,
    }
    assert "tools" not in setup
    assert "translationConfig" not in setup


def test_live_modes_reject_missing_or_misplaced_translation_config():
    from dang.audio.gemini_live import GeminiLiveSetup

    for setup in [
        GeminiLiveSetup("conversation", "fa"),
        GeminiLiveSetup("translation"),
        GeminiLiveSetup("translation", "xx"),
    ]:
        with pytest.raises(ValueError):
            setup.upstream_setup()
