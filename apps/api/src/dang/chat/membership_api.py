from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import secrets
from typing import Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Request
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


class CreateFirebaseInviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: FirebaseMemberRole


class AcceptFirebaseInviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=32, max_length=128)


def _bearer_token(request: Request) -> str:
    authorization = request.headers.get("authorization", "")
    scheme, separator, token = authorization.partition(" ")
    if not separator or scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(status_code=401, detail="Bearer Firebase ID token required")
    return token.strip()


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


    @router.post("/v1/organizations/{organization_id}/invites", status_code=201)
    async def create_invite(
        organization_id: UUID,
        body: CreateFirebaseInviteRequest,
        request: Request,
    ) -> dict[str, str]:
        actor_uid = await authorize_admin(request, organization_id)
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        expires_at = datetime.now(timezone.utc) + timedelta(days=7)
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

    return router
