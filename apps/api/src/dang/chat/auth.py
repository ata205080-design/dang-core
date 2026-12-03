from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import ClassVar, Protocol

from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2 import id_token


class ChatAuthenticationError(RuntimeError):
    pass


class ChatAuthorizationError(RuntimeError):
    pass


class ChatQuotaExceededError(RuntimeError):
    pass


@dataclass(frozen=True)
class ChatPrincipal:
    user_id: str
    organization_id: str
    role: str


class FirebaseTokenVerifier:
    """Verify Firebase ID tokens against the configured Firebase project."""

    def __init__(self, project_id: str) -> None:
        if not project_id.strip():
            raise ValueError("Firebase project ID is required")
        self._project_id = project_id

    async def verify(self, token: str) -> str:
        if not token or len(token) > 16_384:
            raise ChatAuthenticationError("Firebase ID token is invalid")
        try:
            claims = await asyncio.to_thread(
                id_token.verify_firebase_token,
                token,
                GoogleAuthRequest(),
                audience=self._project_id,
            )
        except Exception as exc:
            raise ChatAuthenticationError("Firebase ID token is invalid or expired") from exc
        if not isinstance(claims, dict):
            raise ChatAuthenticationError("Firebase token claims are invalid")
        uid = claims.get("uid") or claims.get("sub")
        if not isinstance(uid, str) or not uid.strip() or len(uid) > 128:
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
