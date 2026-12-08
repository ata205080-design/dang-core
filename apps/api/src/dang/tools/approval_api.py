from __future__ import annotations

from typing import Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from dang.core.dependencies import get_runtime
from dang.integrations.supabase_rest import SupabaseRestClient
from dang.tools.supabase_execution_persistence import SupabaseExecutionPersistence

router = APIRouter(prefix="/v1/approvals", tags=["approvals"])
bearer = HTTPBearer(auto_error=True)


class ApprovalDecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    decision: Literal["approved", "rejected"]
    reason: str | None = Field(default=None, max_length=1000)


def get_supabase_client(request: Request) -> SupabaseRestClient:
    client = get_runtime(request).supabase_rest
    if not isinstance(client, SupabaseRestClient):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Approval service is not configured",
        )
    return client


@router.get("")
async def list_pending_approvals(
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
    client: SupabaseRestClient = Depends(get_supabase_client),  # noqa: B008
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict:
    persistence = SupabaseExecutionPersistence(client)
    try:
        return await persistence.list_pending_approvals(
            access_token=credentials.credentials,
            limit=limit,
            offset=offset,
        )
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if code == 401:
            raise HTTPException(status_code=401, detail="Invalid or expired access token") from exc
        if code == 403:
            raise HTTPException(status_code=403, detail="Approval inbox permission denied") from exc
        raise HTTPException(status_code=502, detail="Approval provider request failed") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="Approval provider request failed") from exc


@router.post("/{approval_id}/decision")
async def decide_approval(
    approval_id: UUID,
    body: ApprovalDecisionBody,
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
    client: SupabaseRestClient = Depends(get_supabase_client),  # noqa: B008
) -> dict:
    persistence = SupabaseExecutionPersistence(client)
    try:
        return await persistence.decide_approval_request(
            approval_id=approval_id,
            decision=body.decision,
            access_token=credentials.credentials,
            reason=body.reason,
        )
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if code == 401:
            raise HTTPException(status_code=401, detail="Invalid or expired access token") from exc
        if code == 403:
            raise HTTPException(status_code=403, detail="Approval permission denied") from exc
        if code == 404:
            raise HTTPException(status_code=404, detail="Approval request not found") from exc
        if code == 409:
            raise HTTPException(status_code=409, detail="Approval request is no longer pending") from exc
        if code == 400:
            raise HTTPException(status_code=400, detail="Invalid approval decision") from exc
        raise HTTPException(status_code=502, detail="Approval provider request failed") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="Approval provider request failed") from exc
