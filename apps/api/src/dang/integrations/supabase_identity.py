from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

import httpx

from dang.integrations.supabase_rest import SupabaseRestClient


class IdentityAuthenticationError(RuntimeError):
    """The supplied Supabase access token is invalid or expired."""


class IdentityAuthorizationError(RuntimeError):
    """The authenticated user has no active membership in the requested tenant."""


class IdentityProviderUnavailableError(RuntimeError):
    """Supabase Auth or membership verification is temporarily unavailable."""


@dataclass(frozen=True)
class AuthenticatedOrganizationUser:
    user_id: UUID
    organization_id: UUID
    role: str


class SupabaseIdentityProvider:
    """Verifies user identity and resolves active organization membership."""

    _ALLOWED_ROLES = frozenset({"owner", "admin", "manager", "operator", "viewer"})

    def __init__(self, client: SupabaseRestClient) -> None:
        self._client = client

    async def authenticate_user(self, *, access_token: str) -> UUID:
        """Verify a Supabase user token without requiring organization membership."""
        try:
            user = await self._client.get_auth_user(access_token)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in {400, 401, 403}:
                raise IdentityAuthenticationError(
                    "Access token is invalid or expired"
                ) from exc
            raise IdentityProviderUnavailableError(
                "Supabase Auth is unavailable"
            ) from exc
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise IdentityProviderUnavailableError(
                "Supabase Auth is unavailable"
            ) from exc
        try:
            return UUID(user["id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise IdentityAuthenticationError(
                "Supabase Auth returned an invalid user ID"
            ) from exc

    async def resolve_active_membership(
        self,
        *,
        organization_id: UUID,
        user_id: UUID,
    ) -> AuthenticatedOrganizationUser:
        """Resolve current membership with the trusted server-side service credential.

        This method is intended for background workers that cannot use a caller's
        access token. It never accepts a role or permission claim from the job
        payload; the active membership row is the sole role source.
        """
        if organization_id.int == 0 or user_id.int == 0:
            raise IdentityAuthorizationError("Organization or user identity is invalid")
        try:
            membership = await self._client.select_one(
                "organization_members",
                {
                    "select": "organization_id,user_id,role,status",
                    "organization_id": f"eq.{organization_id}",
                    "user_id": f"eq.{user_id}",
                    "status": "eq.active",
                    "limit": "1",
                },
            )
        except httpx.HTTPStatusError as exc:
            raise IdentityProviderUnavailableError(
                "Service-side membership verification is unavailable"
            ) from exc
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise IdentityProviderUnavailableError(
                "Service-side membership verification is unavailable"
            ) from exc

        if membership is None:
            raise IdentityAuthorizationError("Active organization membership is required")
        try:
            member_org_id = UUID(membership["organization_id"])
            member_user_id = UUID(membership["user_id"])
            role = membership["role"]
            status = membership["status"]
        except (KeyError, TypeError, ValueError) as exc:
            raise IdentityProviderUnavailableError("Membership record is invalid") from exc
        if (
            member_org_id != organization_id
            or member_user_id != user_id
            or status != "active"
            or role not in self._ALLOWED_ROLES
        ):
            raise IdentityAuthorizationError("Active organization membership is required")
        return AuthenticatedOrganizationUser(
            user_id=user_id,
            organization_id=organization_id,
            role=role,
        )

    async def authenticate(
        self,
        *,
        access_token: str,
        organization_id: UUID,
    ) -> AuthenticatedOrganizationUser:
        if organization_id.int == 0:
            raise IdentityAuthorizationError("Organization is invalid")
        try:
            user = await self._client.get_auth_user(access_token)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in {400, 401, 403}:
                raise IdentityAuthenticationError("Access token is invalid or expired") from exc
            raise IdentityProviderUnavailableError("Supabase Auth is unavailable") from exc
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise IdentityProviderUnavailableError("Supabase Auth is unavailable") from exc

        try:
            user_id = UUID(user["id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise IdentityAuthenticationError("Supabase Auth returned an invalid user ID") from exc

        try:
            membership = await self._client.select_one(
                "organization_members",
                {
                    "select": "organization_id,user_id,role,status",
                    "organization_id": f"eq.{organization_id}",
                    "user_id": f"eq.{user_id}",
                    "status": "eq.active",
                    "limit": "1",
                },
                access_token=access_token,
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in {401, 403}:
                raise IdentityAuthorizationError(
                    "Organization membership could not be verified"
                ) from exc
            raise IdentityProviderUnavailableError("Membership service is unavailable") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise IdentityProviderUnavailableError("Membership service is unavailable") from exc

        if membership is None:
            raise IdentityAuthorizationError("Active organization membership is required")
        try:
            member_org_id = UUID(membership["organization_id"])
            member_user_id = UUID(membership["user_id"])
            role = membership["role"]
            status = membership["status"]
        except (KeyError, TypeError, ValueError) as exc:
            raise IdentityProviderUnavailableError("Membership record is invalid") from exc
        if (
            member_org_id != organization_id
            or member_user_id != user_id
            or status != "active"
            or role not in self._ALLOWED_ROLES
        ):
            raise IdentityAuthorizationError("Active organization membership is required")
        return AuthenticatedOrganizationUser(
            user_id=user_id,
            organization_id=organization_id,
            role=role,
        )
