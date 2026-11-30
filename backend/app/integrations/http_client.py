from urllib.parse import urlparse

import httpx

from app.core.config import get_settings


class IntegrationHostNotAllowed(ValueError):
    pass


class IntegrationHTTPClient:
    """Outbound HTTP client with an explicit host allowlist and conservative defaults."""

    def __init__(self) -> None:
        settings = get_settings()
        self._allowed_hosts = settings.allowed_integration_hosts
        self._timeout = httpx.Timeout(settings.http_timeout_seconds, connect=5.0)
        self._client: httpx.AsyncClient | None = None

    async def start(self) -> None:
        self._client = httpx.AsyncClient(
            timeout=self._timeout,
            follow_redirects=False,
            headers={"User-Agent": "DANG-Core/0.1"},
        )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _validate_url(self, url: str) -> None:
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise IntegrationHostNotAllowed("only_https_urls_are_supported")
        if parsed.hostname.lower() not in self._allowed_hosts:
            raise IntegrationHostNotAllowed("integration_host_not_allowlisted")

    async def request(self, method: str, url: str, **kwargs) -> httpx.Response:
        self._validate_url(url)
        if self._client is None:
            raise RuntimeError("integration_http_client_not_started")
        return await self._client.request(method, url, **kwargs)


integration_http = IntegrationHTTPClient()
