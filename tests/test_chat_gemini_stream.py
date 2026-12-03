from __future__ import annotations

import httpx
import pytest

from dang.chat.gemini_stream import GeminiSSEClient, GeminiStreamError


@pytest.mark.asyncio
async def test_gemini_sse_client_parses_multiple_text_parts_and_keeps_key_out_of_url():
    captured = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["api_key"] = request.headers.get("x-goog-api-key")
        captured["payload"] = request.read().decode()
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=(
                b'data: {"candidates":[{"content":{"parts":[{"text":"Hello "},'
                b'{"text":"world"}]}}]}\n\n'
                b'data: [DONE]\n\n'
            ),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = GeminiSSEClient(http, api_key="server-secret", model="gemini-3.8-flash")
        chunks = [chunk async for chunk in client.stream("hello", language="en")]

    assert chunks == ["Hello ", "world"]
    assert captured["api_key"] == "server-secret"
    assert "server-secret" not in captured["url"]
    assert "gemini-3.8-flash:streamGenerateContent" in captured["url"]
    assert '"text":"hello"' in captured["payload"]


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [400, 401, 403, 429, 500, 503])
async def test_gemini_sse_client_maps_provider_http_errors(status_code):
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, text="provider detail must not leak")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = GeminiSSEClient(http, api_key="secret", model="gemini-3.8-flash")
        with pytest.raises(GeminiStreamError) as error:
            _ = [chunk async for chunk in client.stream("hello", language="en")]

    assert "provider detail" not in str(error.value)


@pytest.mark.asyncio
async def test_gemini_sse_client_rejects_malformed_provider_payload():
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b'data: {"candidates":[]}\n\n')

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = GeminiSSEClient(http, api_key="secret", model="gemini-3.8-flash")
        with pytest.raises(GeminiStreamError, match="invalid data"):
            _ = [chunk async for chunk in client.stream("hello", language="en")]


@pytest.mark.asyncio
async def test_gemini_sse_client_maps_transport_timeout():
    async def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("internal timeout detail")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = GeminiSSEClient(http, api_key="secret", model="gemini-3.8-flash")
        with pytest.raises(GeminiStreamError, match="timed out"):
            _ = [chunk async for chunk in client.stream("hello", language="en")]


def test_gemini_sse_client_requires_server_key_and_valid_model():
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200)

    with pytest.raises(ValueError, match="API key"):
        GeminiSSEClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)), api_key="", model="gemini-3.8-flash")
    with pytest.raises(ValueError, match="model ID"):
        GeminiSSEClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)), api_key="secret", model="not-a-gemini-model")
