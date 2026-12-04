from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from dang.chat.auth import (
    ChatAuthenticationError,
    ChatAuthenticationUnavailableError,
    ChatAuthorizationError,
    ChatMembershipUnavailableError,
)

FirebaseMemberRole = Literal["admin", "manager", "operator", "viewer"]
FirebaseMemberStatus = Literal["active", "suspended", "revoked"]


class ProvisionFirebaseMemberRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    firebase_uid: str = Field(min_length=1, max_length=128)
    role: FirebaseMemberRole


class FirebaseMemberStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: FirebaseMemberStatus


class SetFirebaseMemberRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: FirebaseMemberRole


class CreateFirebaseInviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: FirebaseMemberRole


class AcceptFirebaseInviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=32, max_length=128)


def _bearer_token(request: Request) -> str:
    authorization = request.headers.get("authorization", "")
    scheme, separator, token = authorization.partition(" ")
    token = token.strip()
    if (
        not separator
        or scheme.lower() != "bearer"
        or not token
        or len(token) > 16_384
    ):
        raise HTTPException(status_code=401, detail="Bearer Firebase ID token required")
    return token


def _raise_database_error(exc: httpx.HTTPStatusError) -> None:
    status = exc.response.status_code
    try:
        body = exc.response.json()
    except ValueError:
        body = {}
    code = body.get("code") if isinstance(body, dict) else None
    if code == "42501":
        raise HTTPException(status_code=403, detail="Membership administration is not permitted") from exc
    if code == "P0002":
        raise HTTPException(status_code=404, detail="Organization or membership was not found") from exc
    if code in {"23505", "23514"}:
        raise HTTPException(status_code=409, detail="Membership state conflicts with the requested change") from exc
    if code == "22023":
        raise HTTPException(status_code=422, detail="Membership request is invalid") from exc
    if status >= 500:
        raise HTTPException(status_code=503, detail="Membership service is temporarily unavailable") from exc
    raise HTTPException(status_code=400, detail="Membership request could not be completed") from exc


def build_firebase_membership_router(*, verifier, memberships, supabase_client) -> APIRouter:
    router = APIRouter()

    async def authorize_admin(request: Request, organization_id: UUID) -> str:
        try:
            firebase_uid = await verifier.verify(_bearer_token(request))
            principal = await memberships.resolve(firebase_uid, organization_id)
        except HTTPException:
            raise
        except ChatAuthenticationError as exc:
            raise HTTPException(status_code=401, detail="Firebase ID token is invalid") from exc
        except ChatAuthenticationUnavailableError as exc:
            raise HTTPException(status_code=503, detail="Firebase Auth is temporarily unavailable") from exc
        except ChatAuthorizationError as exc:
            raise HTTPException(status_code=403, detail="Active organization membership is required") from exc
        except ChatMembershipUnavailableError as exc:
            raise HTTPException(status_code=503, detail="Membership verification is temporarily unavailable") from exc
        if principal.role not in {"owner", "admin"}:
            raise HTTPException(status_code=403, detail="Owner or admin role is required")
        return firebase_uid

    @router.get("/v1/organizations/{organization_id}/members")
    async def list_firebase_members(
        organization_id: UUID,
        request: Request,
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=10000),
    ) -> list[dict[str, object]]:
        actor_uid = await authorize_admin(request, organization_id)
        try:
            rows = await supabase_client.rpc(
                "list_firebase_org_members",
                {
                    "p_actor_firebase_uid": actor_uid,
                    "p_organization_id": str(organization_id),
                    "p_limit": limit,
                    "p_offset": offset,
                },
            )
        except httpx.HTTPStatusError as exc:
            _raise_database_error(exc)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise HTTPException(
                status_code=503,
                detail="Membership directory service is temporarily unavailable",
            ) from exc
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise HTTPException(
                status_code=503,
                detail="Membership directory service returned an invalid response",
            )
        return rows

    @router.get("/v1/organizations/{organization_id}/membership-audit")
    async def list_membership_audit(
        organization_id: UUID,
        request: Request,
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=10000),
    ) -> list[dict[str, object]]:
        actor_uid = await authorize_admin(request, organization_id)
        try:
            rows = await supabase_client.rpc(
                "list_firebase_membership_events",
                {
                    "p_actor_firebase_uid": actor_uid,
                    "p_organization_id": str(organization_id),
                    "p_limit": limit,
                    "p_offset": offset,
                },
            )
        except httpx.HTTPStatusError as exc:
            _raise_database_error(exc)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise HTTPException(
                status_code=503,
                detail="Membership audit service is temporarily unavailable",
            ) from exc
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise HTTPException(
                status_code=503,
                detail="Membership audit service returned an invalid response",
            )
        return rows

    @router.post("/v1/organizations/{organization_id}/members", status_code=201)
    async def provision_member(
        organization_id: UUID,
        body: ProvisionFirebaseMemberRequest,
        request: Request,
    ) -> dict[str, str]:
        actor_uid = await authorize_admin(request, organization_id)
        if body.firebase_uid.strip() != body.firebase_uid:
            raise HTTPException(status_code=422, detail="Firebase UID must be trimmed")
        if any(ord(char) < 32 or ord(char) == 127 for char in body.firebase_uid):
            raise HTTPException(status_code=422, detail="Firebase UID contains control characters")
        try:
            member_id = await supabase_client.rpc(
                "provision_firebase_org_member",
                {
                    "p_actor_firebase_uid": actor_uid,
                    "p_organization_id": str(organization_id),
                    "p_target_firebase_uid": body.firebase_uid,
                    "p_role": body.role,
                },
            )
        except httpx.HTTPStatusError as exc:
            _raise_database_error(exc)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=503, detail="Membership service is temporarily unavailable") from exc
        if not isinstance(member_id, str):
            raise HTTPException(status_code=503, detail="Membership service returned an invalid response")
        try:
            normalized_id = str(UUID(member_id))
        except ValueError as exc:
            raise HTTPException(status_code=503, detail="Membership service returned an invalid response") from exc
        return {"membership_id": normalized_id, "status": "active"}

    @router.patch("/v1/organizations/{organization_id}/members/{firebase_uid}")
    async def update_member_status(
        organization_id: UUID,
        firebase_uid: str,
        body: FirebaseMemberStatusRequest,
        request: Request,
    ) -> dict[str, str]:
        actor_uid = await authorize_admin(request, organization_id)
        if (
            not firebase_uid
            or firebase_uid.strip() != firebase_uid
            or len(firebase_uid) > 128
            or any(ord(char) < 32 or ord(char) == 127 for char in firebase_uid)
        ):
            raise HTTPException(status_code=422, detail="Firebase UID is invalid")
        try:
            member_id = await supabase_client.rpc(
                "set_firebase_org_member_status",
                {
                    "p_actor_firebase_uid": actor_uid,
                    "p_organization_id": str(organization_id),
                    "p_target_firebase_uid": firebase_uid,
                    "p_new_status": body.status,
                },
            )
        except httpx.HTTPStatusError as exc:
            _raise_database_error(exc)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=503, detail="Membership service is temporarily unavailable") from exc
        if not isinstance(member_id, str):
            raise HTTPException(status_code=503, detail="Membership service returned an invalid response")
        try:
            normalized_id = str(UUID(member_id))
        except ValueError as exc:
            raise HTTPException(status_code=503, detail="Membership service returned an invalid response") from exc
        return {"membership_id": normalized_id, "status": body.status}



    @router.patch("/v1/organizations/{organization_id}/members/{firebase_uid}/role")
    async def update_member_role(
        organization_id: UUID,
        firebase_uid: str,
        body: SetFirebaseMemberRoleRequest,
        request: Request,
    ) -> dict[str, str]:
        actor_uid = await authorize_admin(request, organization_id)
        if (
            not firebase_uid
            or firebase_uid.strip() != firebase_uid
            or len(firebase_uid) > 128
            or any(ord(char) < 32 or ord(char) == 127 for char in firebase_uid)
        ):
            raise HTTPException(status_code=422, detail="Firebase UID is invalid")
        try:
            member_id = await supabase_client.rpc(
                "set_firebase_org_member_role",
                {
                    "p_actor_firebase_uid": actor_uid,
                    "p_organization_id": str(organization_id),
                    "p_target_firebase_uid": firebase_uid,
                    "p_new_role": body.role,
                },
            )
        except httpx.HTTPStatusError as exc:
            _raise_database_error(exc)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=503, detail="Membership service is temporarily unavailable") from exc
        try:
            normalized_id = str(UUID(member_id))
        except (TypeError, ValueError, AttributeError) as exc:
            raise HTTPException(status_code=503, detail="Membership service returned an invalid response") from exc
        return {"membership_id": normalized_id, "role": body.role}

    @router.get("/v1/organizations/{organization_id}/invites")
    async def list_firebase_invites(
        organization_id: UUID,
        request: Request,
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=10000),
    ) -> list[dict[str, object]]:
        actor_uid = await authorize_admin(request, organization_id)
        try:
            rows = await supabase_client.rpc(
                "list_firebase_org_invites",
                {
                    "p_actor_firebase_uid": actor_uid,
                    "p_organization_id": str(organization_id),
                    "p_limit": limit,
                    "p_offset": offset,
                },
            )
        except httpx.HTTPStatusError as exc:
            _raise_database_error(exc)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise HTTPException(
                status_code=503,
                detail="Invitation directory service is temporarily unavailable",
            ) from exc
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise HTTPException(
                status_code=503,
                detail="Invitation directory service returned an invalid response",
            )
        return rows

    @router.post("/v1/organizations/{organization_id}/invites", status_code=201)
    async def create_invite(
        organization_id: UUID,
        body: CreateFirebaseInviteRequest,
        request: Request,
    ) -> dict[str, str]:
        actor_uid = await authorize_admin(request, organization_id)
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        expires_at = datetime.now(UTC) + timedelta(days=7)
        try:
            invite_id = await supabase_client.rpc(
                "create_firebase_org_invite",
                {
                    "p_actor_firebase_uid": actor_uid,
                    "p_organization_id": str(organization_id),
                    "p_token_hash": token_hash,
                    "p_role": body.role,
                    "p_expires_at": expires_at.isoformat(),
                },
            )
        except httpx.HTTPStatusError as exc:
            _raise_database_error(exc)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=503, detail="Invitation service is temporarily unavailable") from exc
        try:
            normalized_id = str(UUID(invite_id))
        except (ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(status_code=503, detail="Invitation service returned an invalid response") from exc
        # The raw invitation token is returned once; only its SHA-256 hash is persisted.
        return {
            "invite_id": normalized_id,
            "token": token,
            "role": body.role,
            "expires_at": expires_at.isoformat(),
        }

    @router.post("/v1/organizations/invitations/accept", status_code=201)
    async def accept_invite(
        body: AcceptFirebaseInviteRequest,
        request: Request,
    ) -> dict[str, str]:
        try:
            firebase_uid = await verifier.verify(_bearer_token(request))
        except ChatAuthenticationError as exc:
            raise HTTPException(status_code=401, detail="Firebase ID token is invalid") from exc
        except ChatAuthenticationUnavailableError as exc:
            raise HTTPException(status_code=503, detail="Firebase Auth is temporarily unavailable") from exc
        token_hash = hashlib.sha256(body.token.encode("utf-8")).hexdigest()
        try:
            member_id = await supabase_client.rpc(
                "accept_firebase_org_invite",
                {"p_token_hash": token_hash, "p_firebase_uid": firebase_uid},
            )
        except httpx.HTTPStatusError as exc:
            _raise_database_error(exc)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=503, detail="Invitation service is temporarily unavailable") from exc
        try:
            normalized_id = str(UUID(member_id))
        except (ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(status_code=503, detail="Invitation service returned an invalid response") from exc
        return {"membership_id": normalized_id, "status": "active"}

    @router.delete("/v1/organizations/{organization_id}/invites/{invite_id}")
    async def revoke_invite(
        organization_id: UUID,
        invite_id: UUID,
        request: Request,
    ) -> dict[str, bool]:
        actor_uid = await authorize_admin(request, organization_id)
        try:
            result = await supabase_client.rpc(
                "revoke_firebase_org_invite",
                {
                    "p_actor_firebase_uid": actor_uid,
                    "p_organization_id": str(organization_id),
                    "p_invite_id": str(invite_id),
                },
            )
        except httpx.HTTPStatusError as exc:
            _raise_database_error(exc)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=503, detail="Invitation service is temporarily unavailable") from exc
        if result is not True:
            raise HTTPException(status_code=503, detail="Invitation service returned an invalid response")
        return {"revoked": True}


    @router.get("/v1/identity/link/status")
    async def identity_link_status(request: Request) -> dict[str, bool]:
        try:
            firebase_uid = await verifier.verify(_bearer_token(request))
        except ChatAuthenticationError as exc:
            raise HTTPException(status_code=401, detail="Firebase ID token is invalid") from exc
        except ChatAuthenticationUnavailableError as exc:
            raise HTTPException(status_code=503, detail="Firebase Auth is temporarily unavailable") from exc

        supabase_token = request.headers.get("x-supabase-access-token", "").strip()
        if not supabase_token or len(supabase_token) > 16_384:
            raise HTTPException(status_code=401, detail="Supabase access token is required")
        try:
            legacy_user = await supabase_client.get_auth_user(supabase_token)
            supabase_user_id = UUID(legacy_user["id"])
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in {400, 401, 403}:
                raise HTTPException(status_code=401, detail="Supabase access token is invalid") from exc
            raise HTTPException(status_code=503, detail="Supabase Auth is temporarily unavailable") from exc
        except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
            raise HTTPException(status_code=503, detail="Supabase Auth is temporarily unavailable") from exc

        try:
            mapped_user_id = await supabase_client.rpc(
                "resolve_firebase_supabase_user_id",
                {"p_firebase_uid": firebase_uid},
            )
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise HTTPException(
                status_code=503,
                detail="Identity-link status service is temporarily unavailable",
            ) from exc
        if mapped_user_id is None:
            return {"linked": False}
        try:
            if isinstance(mapped_user_id, list) and len(mapped_user_id) == 1:
                row = mapped_user_id[0]
                mapped_user_id = next(iter(row.values()), None) if isinstance(row, dict) else row
            mapped_uuid = UUID(str(mapped_user_id))
        except (TypeError, ValueError, AttributeError) as exc:
            raise HTTPException(
                status_code=503,
                detail="Identity-link status service returned an invalid response",
            ) from exc
        return {"linked": mapped_uuid == supabase_user_id}

    @router.post("/v1/identity/link/challenges", status_code=201)
    async def create_identity_link_challenge(request: Request) -> dict[str, str]:
        try:
            firebase_uid = await verifier.verify(_bearer_token(request))
        except ChatAuthenticationError as exc:
            raise HTTPException(status_code=401, detail="Firebase ID token is invalid") from exc
        except ChatAuthenticationUnavailableError as exc:
            raise HTTPException(status_code=503, detail="Firebase Auth is temporarily unavailable") from exc

        supabase_token = request.headers.get("x-supabase-access-token", "").strip()
        if not supabase_token or len(supabase_token) > 16_384:
            raise HTTPException(status_code=401, detail="Supabase access token is required")
        try:
            legacy_user = await supabase_client.get_auth_user(supabase_token)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in {401, 403}:
                raise HTTPException(status_code=401, detail="Supabase identity proof is invalid") from exc
            raise HTTPException(status_code=503, detail="Supabase Auth is temporarily unavailable") from exc
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=503, detail="Supabase Auth is temporarily unavailable") from exc

        try:
            supabase_user_id = str(UUID(legacy_user["id"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=503, detail="Supabase Auth returned an invalid identity") from exc

        challenge = secrets.token_urlsafe(32)
        challenge_hash = hashlib.sha256(challenge.encode("utf-8")).hexdigest()
        expires_at = datetime.now(UTC) + timedelta(minutes=5)
        try:
            challenge_id = await supabase_client.rpc(
                "create_firebase_identity_link_challenge",
                {
                    "p_firebase_uid": firebase_uid,
                    "p_supabase_user_id": supabase_user_id,
                    "p_token_hash": challenge_hash,
                    "p_expires_at": expires_at.isoformat(),
                },
            )
        except httpx.HTTPStatusError as exc:
            _raise_database_error(exc)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=503, detail="Identity-link service is temporarily unavailable") from exc
        try:
            normalized_id = str(UUID(challenge_id))
        except (TypeError, ValueError, AttributeError) as exc:
            raise HTTPException(status_code=503, detail="Identity-link service returned an invalid response") from exc
        return {
            "challenge_id": normalized_id,
            "challenge": challenge,
            "expires_at": expires_at.isoformat(),
        }

    @router.post("/v1/identity/link/complete")
    async def complete_identity_link(
        body: AcceptFirebaseInviteRequest,
        request: Request,
    ) -> dict[str, int | str]:
        try:
            firebase_uid = await verifier.verify(_bearer_token(request))
        except ChatAuthenticationError as exc:
            raise HTTPException(status_code=401, detail="Firebase ID token is invalid") from exc
        except ChatAuthenticationUnavailableError as exc:
            raise HTTPException(status_code=503, detail="Firebase Auth is temporarily unavailable") from exc

        challenge_hash = hashlib.sha256(body.token.encode("utf-8")).hexdigest()
        try:
            linked_memberships = await supabase_client.rpc(
                "complete_firebase_identity_link",
                {"p_firebase_uid": firebase_uid, "p_token_hash": challenge_hash},
            )
        except httpx.HTTPStatusError as exc:
            _raise_database_error(exc)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=503, detail="Identity-link service is temporarily unavailable") from exc
        if (
            not isinstance(linked_memberships, int)
            or isinstance(linked_memberships, bool)
            or linked_memberships < 0
        ):
            raise HTTPException(status_code=503, detail="Identity-link service returned an invalid response")
        return {"linked_memberships": linked_memberships, "status": "linked"}

    return router
