from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from math import isfinite

import httpx

from dang.knowledge.contracts import KnowledgeHit, KnowledgeRetrievalError


class TEIReranker:
    """Strict adapter for Hugging Face Text Embeddings Inference /rerank."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None = None,
        allow_insecure_http: bool = False,
        timeout_seconds: float = 30.0,
        max_candidates: int = 200,
        batch_size: int = 16,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        normalized_url = base_url.rstrip("/")
        secure_transport = normalized_url.startswith("https://")
        loopback_http = normalized_url.startswith(
            ("http://localhost", "http://127.0.0.1", "http://[::1]")
        )
        explicitly_trusted_http = (
            allow_insecure_http and normalized_url.startswith("http://")
        )
        if not (secure_transport or loopback_http or explicitly_trusted_http):
            raise ValueError(
                "Reranker endpoint must use HTTPS, loopback HTTP, or explicitly trusted internal HTTP"
            )
        if not 1 <= timeout_seconds <= 120:
            raise ValueError("Reranker timeout must be between 1 and 120 seconds")
        if not 1 <= max_candidates <= 200:
            raise ValueError("Reranker candidate limit must be between 1 and 200")
        if not 1 <= batch_size <= 32:
            raise ValueError("Reranker batch size must be between 1 and 32")
        self._url = f"{normalized_url}/rerank"
        self._api_key = api_key
        self._timeout = httpx.Timeout(timeout_seconds, connect=min(timeout_seconds, 5.0))
        self._max_candidates = max_candidates
        self._batch_size = batch_size
        self._transport = transport

    async def rerank(
        self,
        *,
        query: str,
        hits: Sequence[KnowledgeHit],
        limit: int,
    ) -> Sequence[KnowledgeHit]:
        if not query.strip():
            raise ValueError("Reranker query cannot be empty")
        if not hits:
            return ()
        if len(hits) > self._max_candidates:
            raise ValueError("Reranker candidate count exceeds the configured limit")
        if limit < 1:
            raise ValueError("Reranker result limit must be positive")

        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        scored: list[tuple[int, float]] = []
        seen: set[int] = set()
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout,
                transport=self._transport,
                follow_redirects=False,
            ) as client:
                for offset in range(0, len(hits), self._batch_size):
                    batch = hits[offset : offset + self._batch_size]
                    payload = {
                        "query": query,
                        "texts": [hit.content for hit in batch],
                        "raw_scores": False,
                        "return_text": False,
                        "truncate": False,
                    }
                    response = await client.post(self._url, json=payload, headers=headers)
                    response.raise_for_status()
                    ranks = response.json()
                    if not isinstance(ranks, list) or len(ranks) != len(batch):
                        raise KnowledgeRetrievalError(
                            "Reranker returned an incomplete ranking"
                        )
                    for rank in ranks:
                        if not isinstance(rank, dict):
                            raise KnowledgeRetrievalError(
                                "Reranker returned an invalid rank record"
                            )
                        index = rank.get("index")
                        score = rank.get("score")
                        if (
                            type(index) is not int
                            or index < 0
                            or index >= len(batch)
                            or offset + index in seen
                            or isinstance(score, bool)
                            or not isinstance(score, (int, float))
                            or not isfinite(float(score))
                        ):
                            raise KnowledgeRetrievalError(
                                "Reranker returned an invalid index or score"
                            )
                        global_index = offset + index
                        seen.add(global_index)
                        scored.append((global_index, float(score)))
        except (httpx.HTTPError, ValueError) as exc:
            raise KnowledgeRetrievalError("Reranker service request failed") from exc

        if len(seen) != len(hits):
            raise KnowledgeRetrievalError("Reranker omitted one or more candidates")
        ordered = sorted(scored, key=lambda item: (-item[1], item[0]))
        return tuple(replace(hits[index], score=score) for index, score in ordered[:limit])
