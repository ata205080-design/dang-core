from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, ClassVar, Protocol

import firebase_admin
from firebase_admin import auth as firebase_auth


class ChatAuthenticationError(RuntimeError):
    pass


class ChatAuthorizationError(RuntimeError):
    pass


class ChatAuthenticationUnavailableError(RuntimeError):
    pass


class ChatQuotaExceededError(RuntimeError):
    pass


class ChatQuotaUnavailableError(RuntimeError):
    pass


@dataclass(frozen=True)
class ChatPrincipal:
    user_id: str
    organization_id: str
    role: str


class FirebaseTokenVerifier:
    """Verify Firebase ID tokens and reject disabled or revoked Firebase users."""

    def __init__(
        self,
        project_id: str,
        *,
        app_factory: Callable[[str], Any] | None = None,
        token_verifier: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        if not project_id or project_id.strip() != project_id:
            raise ValueError("Firebase project ID must be non-empty and trimmed")
        self._project_id = project_id
        self._app_factory = app_factory or self._get_or_create_app
        self._token_verifier = token_verifier or firebase_auth.verify_id_token
        self._app: Any | None = None

    @staticmethod
    def _get_or_create_app(project_id: str) -> Any:
        app_name = f"dang-chat-{project_id}"
        try:
            return firebase_admin.get_app(app_name)
        except ValueError:
            return firebase_admin.initialize_app(
                options={"projectId": project_id},
                name=app_name,
            )

    async def verify(self, token: str) -> str:
        if not token or len(token) > 16_384:
            raise ChatAuthenticationError("Firebase ID token is invalid")
        try:
            if self._app is None:
                self._app = self._app_factory(self._project_id)
            claims = await asyncio.to_thread(
                self._token_verifier,
                token,
                app=self._app,
                check_revoked=True,
            )
        except (
            firebase_auth.InvalidIdTokenError,
            firebase_auth.RevokedIdTokenError,
            firebase_auth.UserDisabledError,
        ) as exc:
            raise ChatAuthenticationError(
                "Firebase ID token is invalid, expired, revoked, or disabled"
            ) from exc
        except Exception as exc:
            raise ChatAuthenticationUnavailableError(
                "Firebase token verification is temporarily unavailable"
            ) from exc
        if not isinstance(claims, dict):
            raise ChatAuthenticationError("Firebase token claims are invalid")
        uid = claims.get("uid") or claims.get("sub")
        if not isinstance(uid, str) or not uid or uid.strip() != uid or len(uid) > 128:
            raise ChatAuthenticationError("Firebase token has no valid UID")
        return uid


class MembershipResolver(Protocol):
    async def resolve(self, firebase_uid: str) -> ChatPrincipal: ...


class EnvironmentMembershipStub:
    """Temporary server-side allow-list; never accepts tenant or role from request data.

    DANG_CHAT_MEMBERSHIPS_JSON format:
    {"firebase-uid":{"organization_id":"org-id","role":"owner"}}
    Replace with the authoritative text-user_id membership table in the next phase.
    """

    _ROLES: ClassVar[frozenset[str]] = frozenset({"owner", "admin", "manager", "operator", "viewer"})

    @classmethod
    def from_json(cls, raw: str) -> EnvironmentMembershipStub:
        if not isinstance(raw, str) or len(raw) > 65_536:
            raise ValueError("Chat membership JSON exceeds the 64 KiB limit")

        def reject_duplicate_keys(pairs):
            values = {}
            for key, value in pairs:
                if key in values:
                    raise ValueError("Chat membership JSON contains duplicate keys")
                values[key] = value
            return values

        try:
            memberships = json.loads(raw, object_pairs_hook=reject_duplicate_keys)
        except json.JSONDecodeError as exc:
            raise ValueError("Chat membership JSON is invalid") from exc
        if not isinstance(memberships, dict):
            raise TypeError("Chat memberships must be a JSON object")
        return cls(memberships)

    def __init__(self, memberships: dict[str, dict[str, str]]) -> None:
        if not isinstance(memberships, dict):
            raise TypeError("Chat memberships must be an object")
        validated: dict[str, dict[str, str]] = {}
        for firebase_uid, row in memberships.items():
            if (
                not isinstance(firebase_uid, str)
                or not firebase_uid
                or firebase_uid.strip() != firebase_uid
                or len(firebase_uid) > 128
            ):
                raise ValueError("Firebase membership UID is invalid")
            if not isinstance(row, dict) or set(row) != {"organization_id", "role"}:
                raise ValueError("Firebase membership must contain only organization_id and role")
            organization_id = row.get("organization_id")
            role = row.get("role")
            if (
                not isinstance(organization_id, str)
                or not organization_id
                or organization_id.strip() != organization_id
                or len(organization_id) > 128
            ):
                raise ValueError("Membership organization is invalid")
            if not isinstance(role, str) or role not in self._ROLES:
                raise ValueError("Membership role is invalid")
            validated[firebase_uid] = {
                "organization_id": organization_id,
                "role": role,
            }
        self._memberships = validated

    async def resolve(self, firebase_uid: str) -> ChatPrincipal:
        row = self._memberships.get(firebase_uid)
        if not isinstance(row, dict):
            raise ChatAuthorizationError("Active organization membership is required")
        organization_id, role = row.get("organization_id"), row.get("role")
        if not isinstance(organization_id, str) or not organization_id.strip():
            raise ChatAuthorizationError("Membership organization is invalid")
        if role not in self._ROLES:
            raise ChatAuthorizationError("Membership role is invalid")
        return ChatPrincipal(firebase_uid, organization_id, role)
