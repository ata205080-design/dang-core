from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote, urljoin
from uuid import UUID

import httpx


class SupabaseRestClient:
    """Trusted server-side PostgREST and Storage client.

    The service key is used only as the API key. User-scoped operations replace
    the Authorization bearer with the verified caller token so RLS remains active.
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
            "Accept": "application/json",
        }
        # New Supabase secret API keys are opaque, not JWTs. They must be sent
        # only as apikey; the gateway maps them to service_role. Legacy JWT
        # service_role keys still require the Authorization bearer header.
        if not secret_key.startswith(("sb_secret_", "sb_publishable_")):
            self._headers["Authorization"] = f"Bearer {secret_key}"
        self._timeout = httpx.Timeout(timeout_seconds, connect=min(timeout_seconds, 5.0))
        self._storage_timeout = httpx.Timeout(120.0, connect=5.0)
        self._transport = transport

    @staticmethod
    def _validate_table_identifier(table: str) -> None:
        if not table.replace("_", "").isalnum():
            raise ValueError("Invalid table identifier")

    def _headers_for_token(self, access_token: str | None) -> dict[str, str]:
        if access_token is None:
            return dict(self._headers)
        return self._user_headers(self._headers, access_token=access_token)

    async def delete_auth_user(self, user_id: UUID) -> None:
        """Delete an Auth identity with the trusted service-role credential.

        This is intentionally separate from user-scoped operations. Only the
        Auth API's explicit user-not-found response is treated as success;
        unrelated 404s must not be mistaken for a completed deletion.
        """
        if not isinstance(user_id, UUID) or user_id.int == 0:
            raise ValueError("A valid Auth user ID is required")
        url = urljoin(
            self._base_url,
            f"auth/v1/admin/users/{quote(str(user_id), safe='')}",
        )
        async with httpx.AsyncClient(
            timeout=self._timeout,
            transport=self._transport,
            follow_redirects=False,
        ) as client:
            response = await client.delete(url, headers=self._headers)
        if response.status_code == 404:
            try:
                error_body = response.json()
            except ValueError:
                error_body = None
            if isinstance(error_body, dict) and (
                error_body.get("code") == "user_not_found"
                or (
                    isinstance(error_body.get("message"), str)
                    and error_body["message"].strip().casefold() == "user not found"
                )
            ):
                return
        response.raise_for_status()

    async def get_auth_user(self, access_token: str) -> dict[str, Any]:
        headers = self._user_headers(self._headers, access_token=access_token)
        url = urljoin(self._base_url, "auth/v1/user")
        async with httpx.AsyncClient(
            timeout=self._timeout,
            transport=self._transport,
            follow_redirects=False,
        ) as client:
            response = await client.get(url, headers=headers)
            response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict) or not isinstance(body.get("id"), str):
            raise TypeError("Supabase Auth returned an invalid user identity")
        return body

    async def select_one(
        self,
        table: str,
        params: dict[str, str],
        *,
        access_token: str | None = None,
    ) -> dict[str, Any] | None:
        self._validate_table_identifier(table)
        if "organization_id" not in params:
            raise ValueError("Tenant-scoped reads must filter by organization_id")
        url = urljoin(self._base_url, f"rest/v1/{table}")
        async with httpx.AsyncClient(
            timeout=self._timeout,
            transport=self._transport,
            follow_redirects=False,
        ) as client:
            response = await client.get(
                url,
                params=params,
                headers=self._headers_for_token(access_token),
            )
            response.raise_for_status()
        rows = response.json()
        if not isinstance(rows, list) or len(rows) > 1:
            raise ValueError("Expected zero or one database row")
        return rows[0] if rows else None

    async def select_many(
        self,
        table: str,
        params: dict[str, str],
        *,
        max_rows: int = 100,
        access_token: str | None = None,
    ) -> list[dict[str, Any]]:
        self._validate_table_identifier(table)
        if "organization_id" not in params:
            raise ValueError("Tenant-scoped reads must filter by organization_id")
        if not 1 <= max_rows <= 500:
            raise ValueError("Maximum row count must be between 1 and 500")
        query = dict(params)
        requested_limit = query.get("limit")
        if requested_limit is not None:
            try:
                parsed_limit = int(requested_limit)
            except ValueError as exc:
                raise ValueError("Supabase row limit must be an integer") from exc
            if parsed_limit < 1:
                raise ValueError("Supabase row limit must be positive")
            query["limit"] = str(min(parsed_limit, max_rows))
        else:
            query["limit"] = str(max_rows)
        url = urljoin(self._base_url, f"rest/v1/{table}")
        async with httpx.AsyncClient(
            timeout=self._timeout,
            transport=self._transport,
            follow_redirects=False,
        ) as client:
            response = await client.get(
                url,
                params=query,
                headers=self._headers_for_token(access_token),
            )
            response.raise_for_status()
        rows = response.json()
        if (
            not isinstance(rows, list)
            or len(rows) > max_rows
            or any(not isinstance(row, dict) for row in rows)
        ):
            raise ValueError("Supabase returned an invalid or oversized row set")
        return rows

    async def select_active_billing_plans(
        self,
        *,
        access_token: str,
    ) -> list[dict[str, Any]]:
        """Read the globally visible active plan catalog under the caller's RLS identity.

        This deliberately has no caller-supplied table or filter parameters. It is
        the only non-tenant-scoped table read exposed by this client.
        """
        headers = self._user_headers(self._headers, access_token=access_token)
        url = urljoin(self._base_url, "rest/v1/billing_plans")
        params = {
            "select": (
                "id,code,name,currency,interval,price_minor,"
                "included_usage,features,google_play_product_id,apple_product_id"
            ),
            "is_active": "eq.true",
            "order": "price_minor.asc,code.asc",
            "limit": "100",
        }
        async with httpx.AsyncClient(
            timeout=self._timeout,
            transport=self._transport,
            follow_redirects=False,
        ) as client:
            response = await client.get(url, params=params, headers=headers)
            response.raise_for_status()
        rows = response.json()
        if (
            not isinstance(rows, list)
            or len(rows) > 100
            or any(not isinstance(row, dict) for row in rows)
        ):
            raise ValueError("Supabase returned an invalid or oversized billing plan catalog")
        return rows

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
            **self._headers_for_token(access_token),
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(
            timeout=self._timeout,
            transport=self._transport,
            follow_redirects=False,
        ) as client:
            response = await client.post(url, json=payload, headers=headers)
            response.raise_for_status()
        if not response.content:
            return None
        return response.json()

    @staticmethod
    def _storage_url(base_url: str, bucket: str, object_path: str) -> str:
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,62}", bucket):
            raise ValueError("Invalid storage bucket")
        parts = object_path.split("/")
        if (
            not parts
            or any(part in {"", ".", ".."} for part in parts)
            or "\\" in object_path
            or "\x00" in object_path
        ):
            raise ValueError("Invalid storage object path")
        encoded_path = "/".join(quote(part, safe="") for part in parts)
        return urljoin(
            base_url,
            f"storage/v1/object/{quote(bucket, safe='')}/{encoded_path}",
        )

    @staticmethod
    def _user_headers(
        base_headers: dict[str, str],
        *,
        access_token: str,
        content_type: str | None = None,
    ) -> dict[str, str]:
        if not access_token or any(char.isspace() for char in access_token):
            raise ValueError("A verified user access token is required")
        headers = {**base_headers, "Authorization": f"Bearer {access_token}"}
        if content_type is not None:
            headers["Content-Type"] = content_type
        return headers

    async def upload_storage_object(
        self,
        *,
        bucket: str,
        object_path: str,
        content: bytes,
        content_type: str,
        access_token: str,
    ) -> Any:
        if not content:
            raise ValueError("Storage object cannot be empty")
        url = self._storage_url(self._base_url, bucket, object_path)
        headers = self._user_headers(
            self._headers,
            access_token=access_token,
            content_type=content_type,
        )
        headers["x-upsert"] = "false"
        async with httpx.AsyncClient(
            timeout=self._storage_timeout,
            transport=self._transport,
            follow_redirects=False,
        ) as client:
            response = await client.post(url, content=content, headers=headers)
            response.raise_for_status()
        return response.json()

    async def download_storage_object(
        self,
        *,
        bucket: str,
        object_path: str,
        max_bytes: int = 20 * 1024 * 1024,
    ) -> bytes:
        """Download a private object for a trusted worker with a hard byte limit."""
        if not 1 <= max_bytes <= 100 * 1024 * 1024:
            raise ValueError("Storage download limit must be between 1 byte and 100 MiB")
        url = self._storage_url(self._base_url, bucket, object_path)
        content = bytearray()
        async with (
            httpx.AsyncClient(
                timeout=self._storage_timeout,
                transport=self._transport,
                follow_redirects=False,
            ) as client,
            client.stream("GET", url, headers=self._headers) as response,
        ):
            response.raise_for_status()
            declared_length = response.headers.get("content-length")
            if declared_length is not None:
                try:
                    parsed_length = int(declared_length)
                except ValueError as exc:
                    raise ValueError("Storage returned an invalid Content-Length") from exc
                if parsed_length < 0 or parsed_length > max_bytes:
                    raise ValueError("Storage object exceeds the configured download limit")
            async for chunk in response.aiter_bytes():
                if len(content) + len(chunk) > max_bytes:
                    raise ValueError("Storage object exceeds the configured download limit")
                content.extend(chunk)
        if not content:
            raise ValueError("Storage object cannot be empty")
        return bytes(content)

    async def delete_storage_object(
        self,
        *,
        bucket: str,
        object_path: str,
        access_token: str,
    ) -> None:
        url = self._storage_url(self._base_url, bucket, object_path)
        headers = self._user_headers(self._headers, access_token=access_token)
        async with httpx.AsyncClient(
            timeout=self._storage_timeout,
            transport=self._transport,
            follow_redirects=False,
        ) as client:
            response = await client.delete(url, headers=headers)
            response.raise_for_status()
