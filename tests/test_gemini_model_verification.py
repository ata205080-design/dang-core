from __future__ import annotations

import httpx
import pytest

from dang.providers.contracts import (
    ChatMessage,
    GenerationRequest,
    ProviderCapabilities,
    ProviderRejectedError,
)
from dang.providers.gemini import GeminiProvider


def _capabilities(model: str = "gemini-3.8-flash") -> ProviderCapabilities:
    return ProviderCapabilities(
        provider_id="gemini",
        model_id=model,
        local=False,
        supported_tasks=frozenset({"planning", "response", "summarization"}),
        supported_languages=frozenset({"en", "fa"}),
        supports_json_schema=True,
        max_output_tokens=8192,
    )


def _request() -> GenerationRequest:
    return GenerationRequest(
        messages=(ChatMessage(role="user", content="Hello"),),
        task="response",
        language="en",
    )


@pytest.mark.asyncio
async def test_gemini_provider_checks_model_metadata_before_generate_content():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "name": "models/gemini-3.8-flash",
                    "supportedGenerationMethods": ["generateContent", "countTokens"],
                },
            )
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {"parts": [{"text": "Hello back"}]},
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {"promptTokenCount": 2, "candidatesTokenCount": 3},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GeminiProvider(
            model="gemini-3.8-flash",
            api_key="test-api-key",
            capabilities=_capabilities(),
            client=client,
        )
        first = await provider.generate(_request())
        second = await provider.generate(_request())

    assert first.content == "Hello back"
    assert second.model_id == "gemini-3.8-flash"
    assert calls.count("/v1beta/models/gemini-3.8-flash") == 1
    assert calls.count("/v1beta/models/gemini-3.8-flash:generateContent") == 2


@pytest.mark.asyncio
async def test_gemini_provider_rejects_models_without_generate_content():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        return httpx.Response(
            200,
            json={
                "name": "models/gemini-audio-only",
                "supportedGenerationMethods": ["countTokens"],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GeminiProvider(
            model="gemini-audio-only",
            api_key="test-api-key",
            capabilities=_capabilities("gemini-audio-only"),
            client=client,
        )
        with pytest.raises(ProviderRejectedError, match="does not advertise"):
            await provider.generate(_request())

    assert calls == ["GET"]


@pytest.mark.asyncio
async def test_gemini_provider_rejects_model_unavailable_to_api_key():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": {"message": "not found"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GeminiProvider(
            model="gemini-retired-or-inaccessible",
            api_key="test-api-key",
            capabilities=_capabilities("gemini-retired-or-inaccessible"),
            client=client,
        )
        with pytest.raises(ProviderRejectedError, match="not available"):
            await provider.generate(_request())



@pytest.mark.asyncio
async def test_gemini_provider_requires_preview_opt_in():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "name": "models/gemini-3.8-flash-preview",
                    "displayName": "Gemini 3.8 Flash Preview",
                    "supportedGenerationMethods": ["generateContent"],
                },
            )
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {"parts": [{"text": "preview response"}]},
                        "finishReason": "STOP",
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GeminiProvider(
            model="gemini-3.8-flash-preview",
            api_key="test-api-key",
            capabilities=_capabilities("gemini-3.8-flash-preview"),
            client=client,
        )
        with pytest.raises(ProviderRejectedError, match="preview or experimental"):
            await provider.generate(_request())


@pytest.mark.asyncio
async def test_gemini_provider_rejects_retired_models_even_with_preview_opt_in():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "name": "models/gemini-retired",
                "lifecycleStatus": "RETIRED",
                "supportedGenerationMethods": ["generateContent"],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GeminiProvider(
            model="gemini-retired",
            api_key="test-api-key",
            capabilities=_capabilities("gemini-retired"),
            client=client,
            allow_preview_models=True,
        )
        with pytest.raises(ProviderRejectedError, match="retired or deprecated"):
            await provider.generate(_request())
