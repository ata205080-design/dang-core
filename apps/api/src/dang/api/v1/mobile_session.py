"""Authenticated mobile session probe. Does not mint, link or refresh credentials."""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel

from dang.api.v1.agent import agent_bearer, authenticate_staff

router = APIRouter()


class MobileSession(BaseModel):
    organization_id: UUID
    user_id: UUID
    access_role: Literal["owner", "admin", "manager", "operator"]


@router.get("/v1/mobile/session", tags=["mobile"], response_model=MobileSession)
async def verify_mobile_session(
    request: Request,
    response: Response,
    organization_id: UUID,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(agent_bearer)],
) -> MobileSession:
    identity = await authenticate_staff(request, organization_id=organization_id, credentials=credentials)
    if identity.organization_id != organization_id or identity.role not in {"owner", "admin", "manager", "operator"}:
        raise HTTPException(403, "Active staff membership is required")
    response.headers["Cache-Control"] = "no-store"
    return MobileSession(organization_id=organization_id, user_id=identity.user_id, access_role=identity.role)
