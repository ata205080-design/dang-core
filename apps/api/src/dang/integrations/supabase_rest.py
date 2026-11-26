from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin

import httpx


class SupabaseRestClient:
    """Trusted server-side PostgREST client.

    The service key is used only as the API key. For user-authorized RPC calls,
    the caller's verified Supabase access token replaces the Authorization
    bearer so auth.uid() and database role checks execute as that user.
    """

    def __init__(
        self,
        *,
        project_url: str,
        secret_key: str,
        timeout_seconds: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not project_url.startswith("https://"):
            raise ValueError("Supabase project URL must use HTTPS")
        if not secret_key:
            raise ValueError("Supabase secret key is required")
        self._base_url = project_url.rstrip("/") + "/"
        self._headers = {
            "apikey": secret_key,
            "Authorization": f"Bearer {secret_key}",
            "Accept": "application/json",
        }
        self._timeout = httpx.Timeout(timeout_seconds, connect=min(timeout_seconds, 5.0))
        self._transport = transport

    async def select_one(
        self,
        table: str,
        params: dict[str, str],
    ) -> dict[str, Any] | None:
        if not table.replace("_", "").isalnum():
            raise ValueError("Invalid table identifier")
        if "organization_id" not in params:
            raise ValueError("Tenant-scoped reads must filter by organization_id")
        url = urljoin(self._base_url, f"rest/v1/{table}")
        async with httpx.AsyncClient(
            timeout=self._timeout,
            transport=self._transport,
            follow_redirects=False,
        ) as client:
            response = await client.get(url, params=params, headers=self._headers)
            response.raise_for_status()
        rows = response.json()
        if not isinstance(rows, list) or len(rows) > 1:
            raise ValueError("Expected zero or one database row")
        return rows[0] if rows else None

    async def rpc(
        self,
        function_name: str,
        payload: dict[str, Any],
        *,
        access_token: str | None = None,
    ) -> Any:
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,62}", function_name):
            raise ValueError("Invalid RPC function name")
        url = urljoin(self._base_url, f"rest/v1/rpc/{function_name}")
        headers = {
            **self._headers,
            "Content-Type": "application/json",
        }
        if access_token is not None:
            if not access_token or any(char.isspace() for char in access_token):
                raise ValueError("Invalid user access token")
            headers["Authorization"] = f"Bearer {access_token}"
        async with httpx.AsyncClient(
            timeout=self._timeout,
            transport=self._transport,
            follow_redirects=False,
        ) as client:
            response = await client.post(url, json=payload, headers=headers)
            response.raise_for_status()
        return response.json()
