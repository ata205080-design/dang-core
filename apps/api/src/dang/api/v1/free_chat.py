"""Separate plain-text path for the explicitly opted-in free Gemini project."""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, StringConstraints

from dang.api.v1.agent import agent_bearer, authenticate_staff
from dang.core.dependencies import get_runtime
from dang.providers.contracts import (
    ProviderRejectedError,
    ProviderResponseInvalidError,
    ProviderUnavailableError,
)
from dang.providers.gemini_free_chat import FREE_CHAT_MODEL

router = APIRouter()


class FreeChatBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organization_id: UUID
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    language: Literal["fa", "en", "ar", "tr"] = "fa"
    consent: Literal["public-text-only-v1"]


@router.post("/v1/chat/free", tags=["chat"])
async def free_chat(
    request: Request,
    response: Response,
    body: FreeChatBody,
    credentials: HTTPAuthorizationCredentials | None = Depends(agent_bearer),  # noqa: B008
) -> dict:
    identity = await authenticate_staff(request, organization_id=body.organization_id, credentials=credentials)
    feature = get_runtime(request).gemini_free_chat
    if feature is None:
        raise HTTPException(status_code=503, detail="Free chat is unavailable")
    if (identity.organization_id != body.organization_id or identity.role == "viewer"
            or body.organization_id not in feature.organizations):
        raise HTTPException(status_code=403, detail="Free chat is not enabled for this account")
    try:
        text = await feature.answer(text=body.message, language=body.language)
    except (ProviderUnavailableError, ProviderRejectedError, ProviderResponseInvalidError, RuntimeError):
        raise HTTPException(status_code=503, detail="Free chat is unavailable; no fallback was used") from None
    response.headers["Cache-Control"] = "no-store"
    return {"model": FREE_CHAT_MODEL, "text": text}
