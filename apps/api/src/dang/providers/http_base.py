from __future__ import annotations

from urllib.parse import urlsplit

from typing import Any

import httpx

from dang.providers.contracts import (
    GenerationRequest,
    GenerationResponse,
    ProviderCapabilities,
    ProviderRejectedError,
    ProviderResponseInvalidError,
    ProviderUnavailableError,
)


def validate_provider_base_url(value: str, *, allow_loopback_http: bool = True) -> str:
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("Provider URL is invalid") from exc
    if (
        not host
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Provider URL is invalid")
    if parsed.scheme == "https":
        return value.rstrip("/")
    if (
        allow_loopback_http
        and parsed.scheme == "http"
        and host.lower() in {"localhost", "127.0.0.1", "::1"}
    ):
        return value.rstrip("/")
    raise ValueError("Provider URL must use HTTPS except for loopback development endpoints")


class _HTTPProvider:
    def __init__(
        self,
        *,
        capabilities: ProviderCapabilities,
        timeout_seconds: float = 60.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("Provider timeout must be positive")
        self._capabilities = capabilities
        self._timeout = timeout_seconds
        self._client = client

    @property
    def capabilities(self) -> ProviderCapabilities:
        return self._capabilities

    async def _post(self, url: str, *, headers: dict[str, str], payload: dict[str, Any]) -> dict:
        try:
            if self._client is not None:
                response = await self._client.post(
                    url, headers=headers, json=payload, timeout=self._timeout
                )
            else:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    response = await client.post(url, headers=headers, json=payload)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise ProviderUnavailableError("LLM provider is temporarily unavailable") from exc

        if response.status_code == 429 or response.status_code >= 500:
            raise ProviderUnavailableError("LLM provider is temporarily unavailable")
        if response.is_error:
            raise ProviderRejectedError("LLM provider rejected the generation request")
        try:
            body = response.json()
        except ValueError as exc:
            raise ProviderResponseInvalidError("LLM provider returned invalid JSON") from exc
        if not isinstance(body, dict):
            raise ProviderResponseInvalidError("LLM provider returned an invalid response object")
        return body

    @staticmethod
    def _usage(value: object, key: str) -> int | None:
        if not isinstance(value, dict):
            return None
        number = value.get(key)
        return number if isinstance(number, int) and number >= 0 else None
