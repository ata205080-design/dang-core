"""Authenticated mobile session probe. Does not mint, link or refresh credentials."""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel

from dang.api.v1.agent import agent_bearer, authenticate_staff

from dang.core.dependencies import get_runtime
from dang.integrations.mobile_identity_link import (
    InvalidFirebaseSession, MobileLinkUnavailable, verify_mobile_link,
)

router = APIRouter()


class MobileSession(BaseModel):
    organization_id: UUID
    user_id: UUID
    access_role: Literal["owner", "admin", "manager", "operator"]
    firebase_link_verified: bool = False


@router.get("/v1/mobile/session", tags=["mobile"], response_model=MobileSession)
async def verify_mobile_session(
    request: Request,
    response: Response,
    organization_id: UUID,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(agent_bearer)],
    firebase_token: Annotated[str | None, Header(alias="X-Firebase-ID-Token")] = None,
) -> MobileSession:
    identity = await authenticate_staff(request, organization_id=organization_id, credentials=credentials)
    if identity.organization_id != organization_id or identity.role not in {"owner", "admin", "manager", "operator"}:
        raise HTTPException(403, "Active staff membership is required")
    verifier = getattr(request.app.state, "mobile_link_verifier", None)
    if verifier is None and firebase_token is not None:
        raise HTTPException(503, "Firebase link verification is not configured")
    linked = False
    if verifier is not None:
        if firebase_token is None:
            raise HTTPException(401, "A linked Firebase session is required")
        try:
            linked = await verify_mobile_link(
                token=firebase_token, verifier=verifier, supabase_client=get_runtime(request).supabase_rest,
                expected_user=identity.user_id,
            )
        except InvalidFirebaseSession:
            raise HTTPException(401, "Invalid Firebase session") from None
        except MobileLinkUnavailable:
            raise HTTPException(503, "Firebase link verification is unavailable") from None
        if not linked:
            raise HTTPException(403, "Firebase and staff identities are not linked")
    response.headers["Cache-Control"] = "no-store"
    return MobileSession(organization_id=organization_id, user_id=identity.user_id,
                         access_role=identity.role, firebase_link_verified=linked)
