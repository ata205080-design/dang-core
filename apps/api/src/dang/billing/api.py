from __future__ import annotations

import logging
from decimal import Decimal
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from dang.billing.service import (
    BillingAccessError,
    BillingConflictError,
    BillingService,
    BillingUnavailableError,
)
from dang.integrations.supabase_identity import (
    IdentityAuthenticationError,
    IdentityAuthorizationError,
    IdentityProviderUnavailableError,
    SupabaseIdentityProvider,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/billing", tags=["billing"])
bearer = HTTPBearer(auto_error=True)


class UsageRecordBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    organization_id: UUID
    idempotency_key: str = Field(min_length=1, max_length=200)
    category: str = Field(pattern="^(model_input|model_output|tool_execution|memory_storage|knowledge_storage|workflow_execution|compute)$")
    quantity: Decimal = Field(gt=0, max_digits=24, decimal_places=8)
    unit: str = Field(min_length=1, max_length=64)
    provider: str | None = Field(default=None, max_length=100)
    model: str | None = Field(default=None, max_length=160)
    metadata: dict[str, str] = Field(default_factory=dict, max_length=32)


def get_billing_service(request) -> BillingService:
    service = getattr(request.app.state, "billing_service", None)
    if not isinstance(service, BillingService):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Billing service is not configured",
        )
    return service


@router.post("/usage", status_code=status.HTTP_201_CREATED)
async def record_billing_usage(
    body: UsageRecordBody,
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
    service: BillingService = Depends(get_billing_service),  # noqa: B008
) -> dict:
    from fastapi import Request

    request_identity = getattr(record_billing_usage, "_identity_provider", None)
    if request_identity is None:
        raise HTTPException(status_code=503, detail="Billing identity provider is not configured")
    try:
        identity = await request_identity.authenticate(
            access_token=credentials.credentials,
            organization_id=body.organization_id,
        )
    except IdentityAuthenticationError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired access token") from exc
    except IdentityAuthorizationError as exc:
        raise HTTPException(status_code=403, detail="Active organization membership is required") from exc
    except IdentityProviderUnavailableError as exc:
        logger.exception("Billing identity verification failed")
        raise HTTPException(status_code=502, detail="Identity verification service is unavailable") from exc

    try:
        result = await service.record_usage(
            organization_id=identity.organization_id,
            idempotency_key=body.idempotency_key,
            category=body.category,
            quantity=body.quantity,
            unit=body.unit,
            provider=body.provider,
            model=body.model,
            metadata=body.metadata,
            access_token=credentials.credentials,
        )
    except BillingAccessError as exc:
        raise HTTPException(status_code=403, detail="Billing access denied") from exc
    except BillingConflictError as exc:
        raise HTTPException(status_code=409, detail="Idempotency key conflicts with prior usage") from exc
    except BillingUnavailableError as exc:
        logger.exception("Billing usage recording failed")
        raise HTTPException(status_code=502, detail="Billing service is unavailable") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid billing usage request") from exc
    return {
        "usage_record_id": str(result.usage_record_id),
        "ledger_entry_id": str(result.ledger_entry_id),
        "amount_minor": result.amount_minor,
        "currency": result.currency,
        "was_replayed": result.was_replayed,
    }
