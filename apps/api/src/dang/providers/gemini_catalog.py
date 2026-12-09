"""Read-only Google Gemini model discovery; never a source of routing permissions."""
from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import Callable
from time import monotonic

import httpx
from pydantic import BaseModel

_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"
_MODEL_ID = re.compile(r"gemini(?:-[a-z0-9][a-z0-9._-]{0,112})?")
_METHOD = re.compile(r"[A-Za-z][A-Za-z0-9]{0,63}")
_MAX_PAGES = 20
_MAX_PAGE_BYTES = 1_048_576


class CatalogUnavailable(RuntimeError):
    """The upstream source could not provide a complete list."""


class CatalogModel(BaseModel, frozen=True):
    model_id: str
    display_name: str
    supported_generation_methods: tuple[str, ...]


class CatalogResponse(BaseModel, frozen=True):
    provider: str = "gemini"
    configured_default_model: str | None
    models: tuple[CatalogModel, ...]


class GeminiCatalog:
    def __init__(
        self,
        *,
        api_key: str,
        default_model: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if not api_key.strip():
            raise ValueError("A server Gemini API key is required")
        self._api_key = api_key
        self._default = default_model if default_model and _MODEL_ID.fullmatch(default_model) else None
        self._transport = transport
        self._clock = clock
        self._lock = asyncio.Lock()
        self._cached: CatalogResponse | None = None
        self._expires = 0.0
        self._retry_after = 0.0

    async def list_models(self) -> CatalogResponse:
        async with self._lock:
            now = self._clock()
            if self._cached is not None and now < self._expires:
                return self._cached
            if now < self._retry_after:
                raise CatalogUnavailable("Gemini catalog is temporarily unavailable")
            try:
                async with asyncio.timeout(12):
                    models = await self._load()
            except (httpx.HTTPError, TimeoutError, ValueError, RecursionError, CatalogUnavailable):
                self._retry_after = self._clock() + 30
                raise CatalogUnavailable("Gemini catalog is temporarily unavailable") from None
            self._cached = CatalogResponse(configured_default_model=self._default, models=models)
            self._expires = self._clock() + 600
            return self._cached

    async def _load(self) -> tuple[CatalogModel, ...]:
        token: str | None = None
        tokens: set[str] = set()
        models: dict[str, CatalogModel] = {}
        async with httpx.AsyncClient(
            timeout=5, follow_redirects=False, transport=self._transport,
        ) as client:
            for _ in range(_MAX_PAGES):
                params = {"pageSize": "100"}
                if token:
                    params["pageToken"] = token
                async with client.stream(
                    "GET", _MODELS_URL, params=params,
                    headers={"x-goog-api-key": self._api_key, "Accept": "application/json"},
                ) as response:
                    response.raise_for_status()
                    payload = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=65_536):
                        if len(payload) + len(chunk) > _MAX_PAGE_BYTES:
                            raise CatalogUnavailable("Gemini catalog page is too large")
                        payload.extend(chunk)
                page = json.loads(payload)
                if not isinstance(page, dict):
                    raise CatalogUnavailable("Invalid Gemini catalog page")
                entries = page.get("models", [])
                if not isinstance(entries, list) or len(entries) > 100:
                    raise CatalogUnavailable("Invalid Gemini catalog page")
                for entry in entries:
                    model = _parse_model(entry)
                    if model:
                        models[model.model_id] = model
                token = page.get("nextPageToken")
                if token is None or token == "":
                    return tuple(models[key] for key in sorted(models))
                if not isinstance(token, str) or len(token) > 4096 or token in tokens:
                    raise CatalogUnavailable("Invalid Gemini catalog page token")
                tokens.add(token)
        raise CatalogUnavailable("Gemini catalog exceeded pagination limit")


def _parse_model(entry: object) -> CatalogModel | None:
    if not isinstance(entry, dict):
        return None
    name = entry.get("name")
    if not isinstance(name, str) or not name.startswith("models/"):
        return None
    model_id = name.removeprefix("models/")
    if not _MODEL_ID.fullmatch(model_id):
        return None
    display = entry.get("displayName")
    if not isinstance(display, str) or not display.strip() or not display.isprintable():
        display = model_id
    raw_methods = entry.get("supportedGenerationMethods")
    methods = (
        sorted({method for method in raw_methods if isinstance(method, str) and _METHOD.fullmatch(method)})
        if isinstance(raw_methods, list) else []
    )
    return CatalogModel(
        model_id=model_id, display_name=display[:128],
        supported_generation_methods=tuple(methods),
    )


def configured_gemini_catalog() -> GeminiCatalog | None:
    enabled = os.getenv("DANG_GEMINI_CATALOG_ENABLED", "false").strip().lower()
    if enabled == "false":
        return None
    if enabled != "true":
        raise RuntimeError("DANG_GEMINI_CATALOG_ENABLED must be true or false")
    key = os.getenv("DANG_LLM_GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("DANG_GEMINI_CATALOG_ENABLED requires DANG_LLM_GEMINI_API_KEY")
    return GeminiCatalog(
        api_key=key,
        default_model=os.getenv("DANG_LLM_GEMINI_MODEL", "").strip() or None,
    )
