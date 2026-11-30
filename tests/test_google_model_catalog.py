from __future__ import annotations

import asyncio

import httpx

from dang.models.catalog import (
    GoogleModelCatalogService,
    _agent_platform_catalog_host,
    _agent_platform_model,
    _developer_model,
)


class TokenSourceFake:
    async def get_access_token(self) -> str:
        return "adc-test-token"


def test_developer_catalog_normalizes_generation_and_embedding_methods():
    model = _developer_model(
        {
            "name": "models/gemini-4-flash",
            "displayName": "Gemini 4 Flash",
            "description": "Current model",
            "supportedGenerationMethods": ["generateContent", "countTokens", "embedContent"],
            "inputTokenLimit": 100000,
            "outputTokenLimit": 8000,
        }
    )

    assert model is not None
    assert model["id"] == "gemini-4-flash"
    assert model["capabilities"] == [
        "generate_content",
        "text_generation",
        "count_tokens",
        "embeddings",
    ]
    assert model["lifecycle_status"] == "unspecified"
    assert model["availability"] == "catalog_listed_not_execution_verified"
    assert model["execution_eligible"] is False
    assert model["modalities"]["metadata_complete"] is False


def test_catalog_does_not_misclassify_preview_or_non_gemini_models():
    preview = _developer_model(
        {
            "name": "models/gemini-flash-preview",
            "supportedGenerationMethods": ["generateContent"],
        }
    )
    gemma = _developer_model(
        {
            "name": "models/gemma-3-12b",
            "supportedGenerationMethods": ["generateContent"],
        }
    )

    assert preview is not None
    assert preview["lifecycle_status"] == "preview"
    assert gemma is None


def test_agent_platform_catalog_keeps_surface_and_actions_separate():
    model = _agent_platform_model(
        {
            "name": "publishers/google/models/gemini-4-flash",
            "displayName": "Gemini 4 Flash",
            "versionId": "stable",
            "supportedActions": {"deploy": {"modelDisplayName": "Gemini 4 Flash"}},
        }
    )

    assert model is not None
    assert model["surface"] == "agent_platform_model_garden"
    assert model["id"] == "gemini-4-flash"
    assert model["resource_name"] == "publishers/google/models/gemini-4-flash"
    assert model["capabilities"] == ["model_garden_deployable"]
    assert model["availability"] == "model_garden_listed_not_inference_verified"
    assert model["execution_eligible"] is False


def test_catalog_discovers_both_google_surfaces_without_static_model_ids():
    async def run():
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == "generativelanguage.googleapis.com":
                return httpx.Response(
                    200,
                    json={
                        "models": [
                            {
                                "name": "models/gemini-4-flash",
                                "displayName": "Gemini 4 Flash",
                                "supportedGenerationMethods": ["generateContent"],
                            }
                        ]
                    },
                )
            assert request.url.path == "/v1beta1/publishers/google/models"
            assert request.headers["Authorization"] == "Bearer adc-test-token"
            assert request.headers["x-goog-user-project"] == "catalog-test-project"
            return httpx.Response(
                200,
                json={
                    "publisherModels": [
                        {
                            "name": "publishers/google/models/gemini-4-flash",
                            "displayName": "Gemini 4 Flash",
                            "supportedActions": {"deploy": {}},
                        }
                    ]
                },
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        service = GoogleModelCatalogService(
            api_key="developer-api-test-key",
            project_id="catalog-test-project",
            region="us-central1",
            client=client,
            token_source=TokenSourceFake(),
        )
        try:
            result = await service.list_catalog()
        finally:
            await client.aclose()

        assert result["sources"] == {
            "gemini_developer_api": "available",
            "agent_platform_model_garden": "available",
        }
        assert len(result["models"]) == 2
        assert {item["surface"] for item in result["models"]} == {
            "gemini_developer_api",
            "agent_platform_model_garden",
        }
        assert result["execution_verification"] == "not_performed"

    asyncio.run(run())



def test_agent_platform_catalog_uses_supported_endpoint_host_patterns():
    assert _agent_platform_catalog_host("global") == "https://aiplatform.googleapis.com"
    assert _agent_platform_catalog_host("us") == "https://aiplatform.us.rep.googleapis.com"
    assert _agent_platform_catalog_host("eu") == "https://aiplatform.eu.rep.googleapis.com"
    assert (
        _agent_platform_catalog_host("us-central1")
        == "https://us-central1-aiplatform.googleapis.com"
    )



def test_catalog_reports_when_pagination_safety_cap_is_reached():
    async def run():
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request.url.params.get("pageToken"))
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "models/gemini-3.8-flash",
                            "supportedGenerationMethods": ["generateContent"],
                        }
                    ],
                    "nextPageToken": "continue",
                },
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        service = GoogleModelCatalogService(
            api_key="developer-api-test-key",
            client=client,
        )
        try:
            catalog = await service.list_catalog()
        finally:
            await client.aclose()

        assert len(calls) == 20
        assert catalog["pagination_truncated_sources"] == ["gemini_developer_api"]

    asyncio.run(run())
