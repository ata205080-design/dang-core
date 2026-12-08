from __future__ import annotations

import logging
from datetime import datetime
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from dang.core.dependencies import get_runtime
from dang.integrations.supabase_identity import (
    IdentityAuthenticationError,
    IdentityProviderUnavailableError,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/privacy", tags=["privacy"])
bearer = HTTPBearer(auto_error=True)


def _request_row(result: object) -> dict:
    if isinstance(result, list) and len(result) == 1 and isinstance(result[0], dict):
        return result[0]
    if isinstance(result, dict):
        return result
    raise ValueError("Privacy request RPC returned an invalid response")


def _aware_timestamp(value: object) -> datetime:
    parsed = datetime.fromisoformat(str(value))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Privacy request timestamp must include a timezone")
    return parsed


def _validated_status(row: dict) -> tuple[str, datetime | None]:
    state = row.get("status")
    if state not in {"requested", "processing", "completed", "rejected", "cancelled"}:
        raise ValueError("Privacy request status is invalid")
    processed_value = row.get("processed_at")
    processed_at = _aware_timestamp(processed_value) if processed_value is not None else None
    terminal = state in {"completed", "rejected", "cancelled"}
    if terminal != (processed_at is not None):
        raise ValueError("Privacy request processing timestamp is inconsistent")
    return state, processed_at


@router.post("/account-deletion", status_code=202)
async def create_account_deletion_request(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
) -> dict:
    identity_provider = get_runtime(request).identity_provider
    supabase = get_runtime(request).supabase_rest
    if identity_provider is None or supabase is None:
        raise HTTPException(status_code=503, detail="Privacy service is not configured")
    try:
        await identity_provider.authenticate_user(
            access_token=credentials.credentials
        )
    except IdentityAuthenticationError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired access token") from exc
    except IdentityProviderUnavailableError as exc:
        logger.exception("Account deletion identity verification failed")
        raise HTTPException(status_code=502, detail="Identity verification is unavailable") from exc

    try:
        row = _request_row(
            await supabase.rpc(
                "request_account_deletion",
                {},
                access_token=credentials.credentials,
            )
        )
        request_id = UUID(str(row["request_id"]))
        requested_at = _aware_timestamp(row["requested_at"])
        state = str(row["status"])
        was_existing = row["was_existing"]
        if state not in {"requested", "processing"} or not isinstance(was_existing, bool):
            raise ValueError("Privacy request state is invalid")
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in {401, 403}:
            raise HTTPException(status_code=403, detail="Account deletion request was denied") from exc
        logger.exception("Account deletion request could not be stored")
        raise HTTPException(status_code=502, detail="Privacy service is unavailable") from exc
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        logger.exception("Account deletion request could not be stored")
        raise HTTPException(status_code=502, detail="Privacy service is unavailable") from exc

    return {
        "request_id": str(request_id),
        "status": state,
        "requested_at": requested_at.isoformat(),
        "already_requested": was_existing,
        "message": "Your account deletion request has been recorded.",
    }


@router.get("/account-deletion")
async def get_account_deletion_request(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
) -> dict:
    identity_provider = getattr(request.app.state, "identity_provider", None)
    supabase = getattr(request.app.state, "supabase_rest", None)
    if identity_provider is None or supabase is None:
        raise HTTPException(status_code=503, detail="Privacy service is not configured")
    try:
        await identity_provider.authenticate_user(access_token=credentials.credentials)
    except IdentityAuthenticationError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired access token") from exc
    except IdentityProviderUnavailableError as exc:
        logger.exception("Account deletion status identity verification failed")
        raise HTTPException(status_code=502, detail="Identity verification is unavailable") from exc

    try:
        result = await supabase.rpc(
            "get_account_deletion_request",
            {},
            access_token=credentials.credentials,
        )
        if result in (None, []):
            return {"request": None}
        row = _request_row(result)
        state, processed_at = _validated_status(row)
        return {
            "request": {
                "request_id": str(UUID(str(row["request_id"]))),
                "status": state,
                "requested_at": _aware_timestamp(row["requested_at"]).isoformat(),
                "processed_at": processed_at.isoformat() if processed_at else None,
            }
        }
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in {401, 403}:
            raise HTTPException(status_code=403, detail="Account deletion status was denied") from exc
        logger.exception("Account deletion status could not be read")
        raise HTTPException(status_code=502, detail="Privacy service is unavailable") from exc
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        logger.exception("Account deletion status could not be read")
        raise HTTPException(status_code=502, detail="Privacy service is unavailable") from exc
