from __future__ import annotations

from collections.abc import Sequence
from math import isfinite

import httpx


class TextEmbeddingInferenceProvider:
    """BGE-M3-compatible embedding adapter for Hugging Face TEI."""

    def __init__(
        self,
        *,
        base_url: str,
        dimensions: int = 1024,
        api_key: str | None = None,
        allow_insecure_http: bool = False,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
        batch_size: int = 16,
    ) -> None:
        normalized_url = base_url.rstrip("/")
        secure_transport = normalized_url.startswith("https://")
        loopback_http = normalized_url.startswith(
            ("http://localhost", "http://127.0.0.1", "http://[::1]")
        )
        explicitly_trusted_http = allow_insecure_http and normalized_url.startswith("http://")
        if not (secure_transport or loopback_http or explicitly_trusted_http):
            raise ValueError(
                "Embedding endpoint must use HTTPS or loopback HTTP unless explicitly trusted internal HTTP is enabled"
            )
        if dimensions < 1:
            raise ValueError("Embedding dimensions must be positive")
        if not 1 <= timeout_seconds <= 120:
            raise ValueError("Embedding timeout must be between 1 and 120 seconds")
        if not 1 <= batch_size <= 128:
            raise ValueError("Embedding batch size must be between 1 and 128")
        self._url = f"{normalized_url}/embed"
        self._dimensions = dimensions
        self._api_key = api_key
        self._timeout = httpx.Timeout(
            timeout_seconds, connect=min(timeout_seconds, 5.0)
        )
        self._transport = transport
        self._batch_size = batch_size

    async def embed_query(self, text: str) -> Sequence[float]:
        vectors = await self.embed_documents([text])
        return vectors[0]

    async def embed_documents(
        self, texts: Sequence[str]
    ) -> Sequence[Sequence[float]]:
        normalized = [text.strip() for text in texts]
        if not normalized or any(not text for text in normalized):
            raise ValueError("Embedding inputs cannot be empty")
        vectors: list[Sequence[float]] = []
        for offset in range(0, len(normalized), self._batch_size):
            batch = normalized[offset : offset + self._batch_size]
            vectors.extend(await self._embed_batch(batch))
        return vectors

    async def _embed_batch(self, texts: Sequence[str]) -> list[Sequence[float]]:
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
                json={"inputs": list(texts)},
                headers=headers,
            )
            response.raise_for_status()
            payload = response.json()

        if (
            not isinstance(payload, list)
            or len(payload) != len(texts)
            or any(not isinstance(vector, list) for vector in payload)
        ):
            raise TypeError("Embedding service returned an invalid vector payload")

        vectors: list[Sequence[float]] = []
        for vector in payload:
            if len(vector) != self._dimensions:
                raise ValueError(
                    f"Expected {self._dimensions} embedding dimensions, got {len(vector)}"
                )
            if any(
                not isinstance(value, (int, float)) or not isfinite(value)
                for value in vector
            ):
                raise TypeError("Embedding vector contains an invalid numeric value")
            vectors.append(tuple(float(value) for value in vector))
        return vectors
