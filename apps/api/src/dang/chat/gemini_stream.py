from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx


class GeminiStreamError(RuntimeError):
    pass


class GeminiSSEClient:
    """Minimal Gemini streamGenerateContent adapter using a shared AsyncClient."""

    def __init__(self, client: httpx.AsyncClient, *, api_key: str, model: str) -> None:
        if not api_key.strip():
            raise ValueError("Gemini API key is required")
        if not model.startswith("gemini-"):
            raise ValueError("Gemini model ID is invalid")
        self._client = client
        self._api_key = api_key
        self._model = model

    async def stream(self, prompt: str, *, language: str) -> AsyncIterator[str]:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/"
            f"models/{self._model}:streamGenerateContent?alt=sse"
        )
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "systemInstruction": {
                "parts": [{"text": f"Reply in {language}. Be concise and useful."}]
            },
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 2048},
        }
        try:
            async with self._client.stream(
                "POST",
                url,
                headers={"x-goog-api-key": self._api_key, "Content-Type": "application/json"},
                json=payload,
            ) as response:
                if response.status_code == 429 or response.status_code >= 500:
                    raise GeminiStreamError(f"Gemini is temporarily unavailable (HTTP {response.status_code})")
                if response.is_error:
                    raise GeminiStreamError(f"Gemini rejected the request (HTTP {response.status_code})")
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw or raw == "[DONE]":
                        continue
                    try:
                        body = json.loads(raw)
                        parts = body["candidates"][0]["content"]["parts"]
                        for part in parts:
                            text = part.get("text")
                            if isinstance(text, str) and text:
                                yield text
                    except (KeyError, IndexError, TypeError, ValueError) as exc:
                        raise GeminiStreamError("Gemini stream returned invalid data") from exc
        except httpx.TimeoutException as exc:
            raise GeminiStreamError("Gemini request timed out") from exc
        except httpx.TransportError as exc:
            raise GeminiStreamError("Gemini connection failed") from exc
