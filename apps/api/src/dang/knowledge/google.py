from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite
from typing import Any

import httpx


@dataclass(frozen=True)
class DetectedLanguage:
    primary_language: str
    language_tags: tuple[str, ...]
    script_names: tuple[str, ...]
    is_mixed: bool
    confidence: float
    status: str
    sampled: bool


class GoogleGeminiEmbeddingProvider:
    """Google Gemini Embedding 2 adapter for DANG's existing embedding contracts."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-embedding-2",
        dimensions: int = 1024,
        timeout_seconds: float = 30.0,
        max_concurrency: int = 4,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not api_key or any(char.isspace() for char in api_key):
            raise ValueError("A Google Gemini API key is required")
        if model != "gemini-embedding-2":
            raise ValueError("Embedding model must be an approved Google Gemini Embedding 2 model")
        if not 128 <= dimensions <= 3072:
            raise ValueError("Gemini embedding dimensions must be between 128 and 3072")
        if not 1 <= timeout_seconds <= 120:
            raise ValueError("Embedding timeout must be between 1 and 120 seconds")
        if not 1 <= max_concurrency <= 16:
            raise ValueError("Embedding concurrency must be between 1 and 16")
        self._api_key = api_key
        self._model = model
        self._dimensions = dimensions
        self._timeout = httpx.Timeout(timeout_seconds, connect=min(timeout_seconds, 10.0))
        self._max_concurrency = max_concurrency
        self._transport = transport
        self._url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:embedContent"
        )

    @property
    def model(self) -> str:
        return self._model

    async def embed_query(self, text: str) -> Sequence[float]:
        normalized = text.strip()
        if not normalized:
            raise ValueError("Embedding input cannot be empty")
        return await self._embed_one(f"task: search result | query: {normalized}")

    async def embed_documents(
        self, texts: Sequence[str]
    ) -> Sequence[Sequence[float]]:
        normalized = [text.strip() for text in texts]
        if not normalized or any(not text for text in normalized):
            raise ValueError("Embedding inputs cannot be empty")
        semaphore = asyncio.Semaphore(self._max_concurrency)

        async def embed(text: str) -> Sequence[float]:
            async with semaphore:
                return await self._embed_one(f"title: none | text: {text}")

        return await asyncio.gather(*(embed(text) for text in normalized))

    async def _embed_one(self, text: str) -> tuple[float, ...]:
        async with httpx.AsyncClient(
            timeout=self._timeout,
            transport=self._transport,
            follow_redirects=False,
        ) as client:
            response = await client.post(
                self._url,
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "x-goog-api-key": self._api_key,
                },
                json={
                    "content": {"parts": [{"text": text}]},
                    "output_dimensionality": self._dimensions,
                },
            )
            response.raise_for_status()
            payload = response.json()

        try:
            values = payload["embedding"]["values"]
        except (KeyError, TypeError) as exc:
            raise ValueError("Google returned an invalid embedding response") from exc
        if (
            not isinstance(values, list)
            or len(values) != self._dimensions
            or any(
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not isfinite(value)
                for value in values
            )
        ):
            raise ValueError(
                f"Google embedding must contain {self._dimensions} finite numeric values"
            )
        return tuple(float(value) for value in values)


class GoogleGeminiLanguageDetector:
    """Open-vocabulary language and script detection; source text is never rewritten."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-3.8-flash",
        timeout_seconds: float = 45.0,
        max_input_chars: int = 48_000,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not api_key or any(char.isspace() for char in api_key):
            raise ValueError("A Google Gemini API key is required")
        if not re.fullmatch(r"gemini-[A-Za-z0-9][A-Za-z0-9._-]*", model):
            raise ValueError("Language detection model must be a valid Google Gemini model name")
        if not 1_000 <= max_input_chars <= 100_000:
            raise ValueError("Language detection sample must be between 1000 and 100000 chars")
        self._api_key = api_key
        self._model = model
        self._timeout = httpx.Timeout(timeout_seconds, connect=min(timeout_seconds, 10.0))
        self._max_input_chars = max_input_chars
        self._transport = transport
        self._url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent"
        )

    @property
    def model(self) -> str:
        return self._model

    def _sample(self, text: str) -> tuple[str, bool]:
        if len(text) <= self._max_input_chars:
            return text, False
        third = self._max_input_chars // 3
        middle = max(0, (len(text) // 2) - (third // 2))
        tail = len(text) - third
        return "\n[DOCUMENT SAMPLE: beginning]\n".join(
            [text[:third], text[middle:middle + third], text[tail:]]
        ), True

    async def detect(self, text: str) -> DetectedLanguage:
        if not text or not text.strip():
            raise ValueError("Language detection input cannot be empty")
        sample, sampled = self._sample(text)
        prompt = (
            "Identify all natural languages present in SOURCE_TEXT. This is open-vocabulary: "
            "there is no language allowlist. Return BCP-47 language tags when confident; "
            "use 'und' when uncertain. Identify Unicode writing systems/scripts. Do not "
            "translate, summarize, normalize, or rewrite the source. Do not infer a language "
            "from names or metadata alone. Return JSON with exactly these fields: "
            "primary_language (string), language_tags (array of strings), "
            "script_names (array of strings), is_mixed (boolean), confidence (number 0..1). "
            "SOURCE_TEXT:\n" + sample
        )
        async with httpx.AsyncClient(
            timeout=self._timeout,
            transport=self._transport,
            follow_redirects=False,
        ) as client:
            response = await client.post(
                self._url,
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "x-goog-api-key": self._api_key,
                },
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "responseMimeType": "application/json",
                        "temperature": 0,
                        "maxOutputTokens": 512,
                    },
                },
            )
            response.raise_for_status()
            payload = response.json()
        try:
            raw = "".join(
                part.get("text", "")
                for part in payload["candidates"][0]["content"]["parts"]
            )
            result: dict[str, Any] = json.loads(raw)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise ValueError("Google returned an invalid language detection response") from exc

        primary = result.get("primary_language")
        tags = result.get("language_tags")
        scripts = result.get("script_names")
        mixed = result.get("is_mixed")
        confidence = result.get("confidence")
        language_tag_pattern = re.compile(
            r"^(?:und|[A-Za-z0-9]{1,8}(?:-[A-Za-z0-9]{1,8})*)$"
        )
        if (
            not isinstance(primary, str)
            or not language_tag_pattern.fullmatch(primary.strip())
            or len(primary.strip()) > 63
            or not isinstance(tags, list)
            or not tags
            or any(
                not isinstance(tag, str)
                or len(tag.strip()) > 63
                or not language_tag_pattern.fullmatch(tag.strip())
                for tag in tags
            )
            or not isinstance(scripts, list)
            or any(not isinstance(script, str) or not script.strip() for script in scripts)
            or not isinstance(mixed, bool)
            or isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not 0 <= confidence <= 1
        ):
            raise ValueError("Google returned invalid language metadata")
        accepted = float(confidence) >= 0.6
        return DetectedLanguage(
            primary_language=primary.strip() if accepted else "und",
            language_tags=tuple(dict.fromkeys(tags)) if accepted else ("und",),
            script_names=tuple(dict.fromkeys(scripts)),
            is_mixed=mixed if accepted else False,
            confidence=float(confidence) if accepted else 0.0,
            status="detected" if accepted else "uncertain",
            sampled=sampled,
        )
