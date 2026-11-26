from __future__ import annotations

from collections.abc import Sequence

import httpx


class TextEmbeddingInferenceProvider:
    """BGE-M3-compatible query embedding adapter for Hugging Face TEI."""

    def __init__(
        self,
        *,
        base_url: str,
        dimensions: int = 1024,
        api_key: str | None = None,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        normalized_url = base_url.rstrip("/")
        if not (
            normalized_url.startswith("https://")
            or normalized_url.startswith("http://localhost")
            or normalized_url.startswith("http://127.0.0.1")
        ):
            raise ValueError("Embedding endpoint must use HTTPS or loopback HTTP")
        if dimensions < 1:
            raise ValueError("Embedding dimensions must be positive")
        if not 1 <= timeout_seconds <= 120:
            raise ValueError("Embedding timeout must be between 1 and 120 seconds")
        self._url = f"{normalized_url}/embed"
        self._dimensions = dimensions
        self._api_key = api_key
        self._timeout = httpx.Timeout(
            timeout_seconds, connect=min(timeout_seconds, 5.0)
        )
        self._transport = transport

    async def embed_query(self, text: str) -> Sequence[float]:
        normalized = text.strip()
        if not normalized:
            raise ValueError("Embedding input cannot be empty")
        headers = {"Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        async with httpx.AsyncClient(
            timeout=self._timeout,
            transport=self._transport,
            follow_redirects=False,
        ) as client:
            response = await client.post(
                self._url,
                json={"inputs": [normalized]},
                headers=headers,
            )
            response.raise_for_status()
            payload = response.json()

        if (
            not isinstance(payload, list)
            or len(payload) != 1
            or not isinstance(payload[0], list)
        ):
            raise TypeError("Embedding service returned an invalid vector payload")
        vector = payload[0]
        if len(vector) != self._dimensions:
            raise ValueError(
                f"Expected {self._dimensions} embedding dimensions, got {len(vector)}"
            )
        if any(not isinstance(value, (int, float)) for value in vector):
            raise TypeError("Embedding vector contains a non-numeric value")
        return tuple(float(value) for value in vector)
