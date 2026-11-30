"""Authenticated action and durable operation endpoints."""

from __future__ import annotations

import logging
from dataclasses import asdict
from hmac import compare_digest
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from dang.core.agent import AgentCore
from dang.integrations.supabase_identity import (
    IdentityAuthenticationError,
    IdentityAuthorizationError,
    IdentityProviderUnavailableError,
    SupabaseIdentityProvider,
)
from dang.schemas.tools import OperationAcceptBody, OperationResolveBody
from dang.tools.operation_ledger import SupabaseOperationLedger
from dang.tools.operation_worker import OperationOutboxWorker
from dang.tools.contracts import TrustedExecutionContext

logger = logging.getLogger(__name__)
operation_bearer = HTTPBearer(auto_error=False)


def build_actions_router(
    *,
    agent_core: AgentCore | None,
    identity_provider: SupabaseIdentityProvider,
    operation_ledger: SupabaseOperationLedger | None,
    operation_worker: OperationOutboxWorker | None,
    operation_worker_key: str,
) -> APIRouter:
    """Build existing operation endpoints around injected runtime services."""
    router = APIRouter()

        @router.post("/v1/operations/accept", tags=["operations"])
        async def accept_operation(
            body: OperationAcceptBody,
            credentials: HTTPAuthorizationCredentials | None = Depends(agent_bearer),  # noqa: B008
        ):
            if agent_core is None or operation_ledger is None:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Durable operation acceptance is not configured",
                )
            if credentials is None or not credentials.credentials:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Bearer access token is required",
                )
            try:
                identity = await identity_provider.authenticate(
                    access_token=credentials.credentials,
                    organization_id=body.organization_id,
                )
            except IdentityAuthenticationError as exc:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid or expired access token",
                ) from exc
            except IdentityAuthorizationError as exc:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Active organization membership is required",
                ) from exc
            except IdentityProviderUnavailableError as exc:
                logger.exception("Operation acceptance identity verification failed")
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Identity verification service is unavailable",
                ) from exc
    
            context = TrustedExecutionContext(
                request_id=body.request_id or uuid4(),
                trace_id=uuid4(),
                organization_id=identity.organization_id,
                user_id=identity.user_id,
                role=identity.role,
                permissions=set(),
            )
            try:
                result = await agent_core.accept_operation(
                    request=body.request,
                    context=context,
                )
            except httpx.HTTPError as exc:
                logger.exception("Durable operation acceptance failed")
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Operation acceptance service is unavailable",
                ) from exc
            except (TypeError, ValueError, RuntimeError) as exc:
                logger.exception("Durable operation acceptance failed")
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Operation request could not be accepted",
                ) from exc
    
            if result.error_code:
                error_status = {
                    "TOOL_NOT_FOUND": status.HTTP_404_NOT_FOUND,
                    "POLICY_DENIED": status.HTTP_403_FORBIDDEN,
                    "OPERATION_IDEMPOTENCY_CONFLICT": status.HTTP_409_CONFLICT,
                    "INVALID_TOOL_ARGUMENTS": status.HTTP_422_UNPROCESSABLE_ENTITY,
                    "TOOL_VERSION_MISMATCH": status.HTTP_422_UNPROCESSABLE_ENTITY,
                }.get(result.error_code)
                if error_status is not None:
                    raise HTTPException(
                        status_code=error_status,
                        detail={
                            "code": result.error_code,
                            "operation_id": (
                                str(result.operation_id) if result.operation_id else None
                            ),
                        },
                    )
            if result.status.value == "rejected":
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={"code": result.error_code or "OPERATION_REJECTED"},
                )
            if result.status.value == "failed":
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail={"code": result.error_code or "OPERATION_ACCEPTANCE_FAILED"},
                )
            response_status = (
                status.HTTP_202_ACCEPTED
                if result.status.value in {"accepted", "awaiting_approval"}
                else status.HTTP_200_OK
            )
            return JSONResponse(
                status_code=response_status,
                content=result.model_dump(mode="json"),
            )
    
        @router.get(
            "/v1/operations/{operation_id}",
            tags=["operations"],
        )
        async def get_operation_status(
            operation_id: UUID,
            organization_id: UUID,
            credentials: HTTPAuthorizationCredentials | None = Depends(agent_bearer),  # noqa: B008
        ) -> dict:
            if operation_ledger is None:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Operation status is not configured",
                )
            if credentials is None or not credentials.credentials:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Bearer access token is required",
                )
            try:
                await identity_provider.authenticate(
                    access_token=credentials.credentials,
                    organization_id=organization_id,
                )
                operation = await operation_ledger.get_status(
                    organization_id=organization_id,
                    operation_id=operation_id,
                    access_token=credentials.credentials,
                )
            except IdentityAuthenticationError as exc:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid or expired access token",
                ) from exc
            except IdentityAuthorizationError as exc:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Active organization membership is required",
                ) from exc
            except IdentityProviderUnavailableError as exc:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Identity verification service is unavailable",
                ) from exc
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in {401, 403}:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Operation is unavailable",
                    ) from exc
                logger.exception("Operation status lookup failed")
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Operation status service is unavailable",
                ) from exc
            except (httpx.HTTPError, TypeError, ValueError) as exc:
                logger.exception("Operation status lookup failed")
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Operation status service is unavailable",
                ) from exc
            if operation is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Operation not found")
            return operation
    
        @router.post(
            "/v1/operations/{operation_id}/resolve",
            tags=["operations"],
        )
        async def resolve_unknown_operation(
            operation_id: UUID,
            body: OperationResolveBody,
            credentials: HTTPAuthorizationCredentials | None = Depends(agent_bearer),  # noqa: B008
        ) -> dict:
            if operation_ledger is None:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Operation resolution is not configured",
                )
            if credentials is None or not credentials.credentials:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Bearer access token is required",
                )
            try:
                identity = await identity_provider.authenticate(
                    access_token=credentials.credentials,
                    organization_id=body.organization_id,
                )
            except IdentityAuthenticationError as exc:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid or expired access token",
                ) from exc
            except IdentityAuthorizationError as exc:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Active organization membership is required",
                ) from exc
            except IdentityProviderUnavailableError as exc:
                logger.exception("Operation resolution identity verification failed")
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Identity verification service is unavailable",
                ) from exc
    
            if identity.role not in {"owner", "admin", "manager"}:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="An active organization manager is required",
                )
            try:
                resolved = await operation_ledger.resolve_unknown_operation(
                    organization_id=identity.organization_id,
                    operation_id=operation_id,
                    resolver_user_id=identity.user_id,
                    resolution=body.resolution,
                    reason=body.reason,
                    result=body.result,
                )
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in {400, 422}:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail="Operation resolution request is invalid",
                    ) from exc
                if exc.response.status_code in {401, 403}:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Operation resolution is not authorized",
                    ) from exc
                if exc.response.status_code == 409:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Operation is not awaiting unknown-outcome resolution",
                    ) from exc
                logger.exception("Unknown operation resolution failed")
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Operation resolution service is unavailable",
                ) from exc
            except httpx.HTTPError as exc:
                logger.exception("Unknown operation resolution failed")
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Operation resolution service is unavailable",
                ) from exc
            except (TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Operation resolution request is invalid",
                ) from exc
            if not resolved:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Operation is not awaiting unknown-outcome resolution",
                )
            return {
                "operation_id": str(operation_id),
                "status": body.resolution,
                "resolved": True,
            }
    
        @router.post(
            "/internal/operations/run-batch",
            tags=["internal"],
            include_in_schema=False,
        )
        async def run_operation_batch(
            x_dang_operation_worker_key: str | None = Header(
                default=None,
                alias="X-DANG-Operation-Worker-Key",
            ),
            limit: int = 25,
        ) -> dict:
            if operation_worker is None or len(operation_worker_key) < 32:
                raise HTTPException(status_code=503, detail="Operation worker is not configured")
            if (
                not x_dang_operation_worker_key
                or not compare_digest(x_dang_operation_worker_key, operation_worker_key)
            ):
                raise HTTPException(status_code=401, detail="Unauthorized")
            try:
                report = await operation_worker.run_once(limit=limit)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="Invalid operation batch limit") from exc
            return asdict(report)
    

    return router
