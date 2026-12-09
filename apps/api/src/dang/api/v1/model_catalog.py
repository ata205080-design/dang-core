"""Authenticated organization-facing model metadata (not a generation endpoint)."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials

from dang.api.v1.agent import agent_bearer, authenticate_staff
from dang.core.dependencies import get_runtime
from dang.providers.gemini_catalog import CatalogResponse, CatalogUnavailable

router = APIRouter()


@router.get("/v1/models/gemini", tags=["models"], response_model=CatalogResponse)
async def gemini_models(
    request: Request,
    response: Response,
    organization_id: UUID,
    credentials: HTTPAuthorizationCredentials | None = Depends(agent_bearer),  # noqa: B008
) -> CatalogResponse:
    identity = await authenticate_staff(
        request, organization_id=organization_id, credentials=credentials,
    )
    if identity.organization_id != organization_id or identity.role == "viewer":
        raise HTTPException(status_code=403, detail="Operator-level membership is required")
    catalog = get_runtime(request).gemini_catalog
    if catalog is None:
        raise HTTPException(status_code=503, detail="Gemini catalog is not configured")
    try:
        result = await catalog.list_models()
    except CatalogUnavailable:
        raise HTTPException(status_code=503, detail="Gemini catalog is temporarily unavailable") from None
    response.headers["Cache-Control"] = "no-store"
    return result
