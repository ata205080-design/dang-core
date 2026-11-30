from __future__ import annotations

import json
import logging
from decimal import Decimal
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from dang.billing.google_play import (
    GooglePlayPurchaseVerifier,
    GooglePlayServiceAccountTokenProvider,
    PurchaseVerificationRejectedError,
    google_play_obfuscated_account_id,
)
from dang.billing.google_play_service import (
    GooglePlaySubscriptionConflictError,
    GooglePlaySubscriptionService,
    GooglePlaySubscriptionUnavailableError,
)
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
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/billing", tags=["billing"])
bearer = HTTPBearer(auto_error=True)


class UsageRecordBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    organization_id: UUID
    idempotency_key: str = Field(min_length=1, max_length=200)
    category: str = Field(
        pattern="^(model_input|model_output|tool_execution|memory_storage|knowledge_storage|workflow_execution|compute)$"
    )
    quantity: Decimal = Field(gt=0, max_digits=24, decimal_places=8)
    unit: str = Field(min_length=1, max_length=64)
    provider: str | None = Field(default=None, max_length=100)
    model: str | None = Field(default=None, max_length=160)
    metadata: dict[str, str] = Field(default_factory=dict, max_length=32)


class GooglePlayPurchaseBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    organization_id: UUID
    package_name: str = Field(min_length=3, max_length=255)
    product_id: str = Field(min_length=1, max_length=200)
    purchase_token: str = Field(min_length=1, max_length=4096)


def get_billing_service(request: Request) -> BillingService:
    service = getattr(request.app.state, "billing_service", None)
    if not isinstance(service, BillingService):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Billing service is not configured",
        )
    return service


def get_google_play_subscription_service(request: Request) -> GooglePlaySubscriptionService | None:
    configured = getattr(request.app.state, "google_play_subscription_service", None)
    if isinstance(configured, GooglePlaySubscriptionService):
        return configured

    settings = getattr(request.app.state, "settings", None)
    if settings is None:
        from dang.core.config import get_settings

        settings = get_settings()
    package_name = settings.google_play_package_name.strip()
    service_account_json = settings.google_play_service_account_json.get_secret_value()
    supabase_client = getattr(request.app.state, "supabase_rest", None)
    if not package_name or not service_account_json or supabase_client is None:
        return None

    try:
        service_account_info = json.loads(service_account_json)
        if not isinstance(service_account_info, dict):
            return None
        token_provider = GooglePlayServiceAccountTokenProvider.from_service_account_info(
            service_account_info
        )
        verifier = GooglePlayPurchaseVerifier(
            package_name=package_name,
            access_token_provider=token_provider,
        )
        configured = GooglePlaySubscriptionService(
            client=supabase_client,
            verifier=verifier,
        )
    except (ValueError, RuntimeError, ImportError):
        logger.exception("Google Play billing configuration could not be initialized")
        return None

    request.app.state.google_play_subscription_service = configured
    return configured


@router.get("/plans")
async def get_active_billing_plans(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
) -> dict:
    identity_provider = getattr(request.app.state, "identity_provider", None)
    supabase = getattr(request.app.state, "supabase_rest", None)
    if identity_provider is None or supabase is None:
        raise HTTPException(status_code=503, detail="Billing identity provider is not configured")

    try:
        await identity_provider.authenticate_user(
            access_token=credentials.credentials
        )
    except IdentityAuthenticationError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired access token") from exc
    except IdentityProviderUnavailableError as exc:
        logger.exception("Billing plan catalog identity verification failed")
        raise HTTPException(status_code=502, detail="Identity verification service is unavailable") from exc

    try:
        rows = await supabase.select_many(
            "billing_plans",
            {
                "select": (
                    "id,code,name,currency,interval,price_minor,"
                    "included_usage,features,google_play_product_id"
                ),
                "is_active": "eq.true",
                "order": "price_minor.asc,code.asc",
                "limit": "100",
            },
            max_rows=100,
            access_token=credentials.credentials,
        )
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        logger.exception("Billing plan catalog read failed")
        raise HTTPException(status_code=502, detail="Billing plan catalog is unavailable") from exc

    allowed_fields = (
        "id", "code", "name", "currency", "interval", "price_minor",
        "included_usage", "features", "google_play_product_id",
    )
    plans = []
    for row in rows:
        plan = {key: row[key] for key in allowed_fields if key in row}
        for json_field in ("included_usage", "features"):
            if not isinstance(plan.get(json_field), dict):
                plan[json_field] = {}
        plans.append(plan)
    return {"plans": plans}


@router.post("/usage", status_code=status.HTTP_201_CREATED)
async def record_billing_usage(
    body: UsageRecordBody,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
    service: BillingService = Depends(get_billing_service),  # noqa: B008
) -> dict:
    identity_provider = getattr(request.app.state, "identity_provider", None)
    if identity_provider is None:
        raise HTTPException(status_code=503, detail="Billing identity provider is not configured")
    try:
        identity = await identity_provider.authenticate(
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


@router.get("/subscriptions/{organization_id}")
async def get_organization_subscription(
    organization_id: UUID,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
) -> dict:
    identity_provider = getattr(request.app.state, "identity_provider", None)
    supabase = getattr(request.app.state, "supabase_rest", None)
    if identity_provider is None or supabase is None:
        raise HTTPException(status_code=503, detail="Billing identity provider is not configured")

    try:
        identity = await identity_provider.authenticate(
            access_token=credentials.credentials,
            organization_id=organization_id,
        )
    except IdentityAuthenticationError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired access token") from exc
    except IdentityAuthorizationError as exc:
        raise HTTPException(status_code=403, detail="Active organization membership is required") from exc
    except IdentityProviderUnavailableError as exc:
        logger.exception("Subscription identity verification failed")
        raise HTTPException(status_code=502, detail="Identity verification service is unavailable") from exc

    try:
        rows = await supabase.select_many(
            "organization_subscriptions",
            {
                "select": (
                    "id,plan_id,provider,status,currency,current_period_start,"
                    "current_period_end,cancel_at_period_end,created_at,updated_at,"
                    "plan:billing_plans(id,code,name,interval,price_minor,currency)"
                ),
                "organization_id": f"eq.{identity.organization_id}",
                "order": "updated_at.desc",
                "limit": "1",
            },
            max_rows=1,
            access_token=credentials.credentials,
        )
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        logger.exception("Subscription read failed")
        raise HTTPException(status_code=502, detail="Subscription service is unavailable") from exc

    if not rows:
        return {"organization_id": str(identity.organization_id), "subscription": None}
    row = rows[0]
    allowed_fields = (
        "id", "plan_id", "provider", "status", "currency",
        "current_period_start", "current_period_end",
        "cancel_at_period_end", "created_at", "updated_at", "plan",
    )
    safe_subscription = {key: row[key] for key in allowed_fields if key in row}
    return {
        "organization_id": str(identity.organization_id),
        "subscription": safe_subscription,
    }


@router.get("/google-play/account-binding/{organization_id}")
async def get_google_play_account_binding(
    organization_id: UUID,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
) -> dict:
    identity_provider = getattr(request.app.state, "identity_provider", None)
    if identity_provider is None:
        raise HTTPException(status_code=503, detail="Billing identity provider is not configured")
    try:
        identity = await identity_provider.authenticate(
            access_token=credentials.credentials,
            organization_id=organization_id,
        )
    except IdentityAuthenticationError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired access token") from exc
    except IdentityAuthorizationError as exc:
        raise HTTPException(status_code=403, detail="Active organization membership is required") from exc
    except IdentityProviderUnavailableError as exc:
        logger.exception("Google Play account-binding identity verification failed")
        raise HTTPException(status_code=502, detail="Identity verification service is unavailable") from exc

    return {
        "organization_id": str(identity.organization_id),
        "obfuscated_account_id": google_play_obfuscated_account_id(identity.organization_id),
    }


@router.post("/google-play/purchases", status_code=status.HTTP_200_OK)
async def activate_google_play_purchase(
    body: GooglePlayPurchaseBody,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
) -> dict:
    identity_provider = getattr(request.app.state, "identity_provider", None)
    service = get_google_play_subscription_service(request)
    if identity_provider is None:
        raise HTTPException(status_code=503, detail="Billing identity provider is not configured")
    if service is None:
        raise HTTPException(status_code=503, detail="Google Play billing is not configured")

    try:
        identity = await identity_provider.authenticate(
            access_token=credentials.credentials,
            organization_id=body.organization_id,
        )
    except IdentityAuthenticationError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired access token") from exc
    except IdentityAuthorizationError as exc:
        raise HTTPException(status_code=403, detail="Active organization membership is required") from exc
    except IdentityProviderUnavailableError as exc:
        logger.exception("Google Play identity verification failed")
        raise HTTPException(status_code=502, detail="Identity verification service is unavailable") from exc

    if identity.role not in {"owner", "admin"}:
        raise HTTPException(
            status_code=403,
            detail="Organization owner or admin role is required to manage subscriptions",
        )

    try:
        return await service.activate(
            organization_id=identity.organization_id,
            package_name=body.package_name,
            product_id=body.product_id,
            purchase_token=body.purchase_token,
            access_token=credentials.credentials,
        )
    except PurchaseVerificationRejectedError as exc:
        raise HTTPException(status_code=422, detail="Google Play purchase could not be verified") from exc
    except GooglePlaySubscriptionConflictError as exc:
        raise HTTPException(status_code=409, detail="Purchase is already linked to another organization") from exc
    except GooglePlaySubscriptionUnavailableError as exc:
        logger.exception("Google Play subscription activation failed")
        raise HTTPException(status_code=502, detail="Google Play billing is temporarily unavailable") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid Google Play purchase request") from exc


@router.get("/ledger/{organization_id}")
async def get_organization_billing_ledger(
    organization_id: UUID,
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
) -> dict:
    identity_provider = getattr(request.app.state, "identity_provider", None)
    supabase = getattr(request.app.state, "supabase_rest", None)
    if identity_provider is None or supabase is None:
        raise HTTPException(status_code=503, detail="Billing identity provider is not configured")

    try:
        identity = await identity_provider.authenticate(
            access_token=credentials.credentials,
            organization_id=organization_id,
        )
    except IdentityAuthenticationError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired access token") from exc
    except IdentityAuthorizationError as exc:
        raise HTTPException(status_code=403, detail="Active organization membership is required") from exc
    except IdentityProviderUnavailableError as exc:
        logger.exception("Billing ledger identity verification failed")
        raise HTTPException(status_code=502, detail="Identity verification service is unavailable") from exc

    try:
        rows = await supabase.select_many(
            "billing_ledger_entries",
            {
                "select": "id,entry_type,amount_minor,currency,source_type,description,created_at",
                "organization_id": f"eq.{identity.organization_id}",
                "order": "created_at.desc,id.desc",
                "limit": str(limit + 1),
                "offset": str(offset),
            },
            max_rows=101,
            access_token=credentials.credentials,
        )
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        logger.exception("Billing ledger read failed")
        raise HTTPException(status_code=502, detail="Billing history is unavailable") from exc

    has_more = len(rows) > limit
    visible_rows = rows[:limit]
    allowed_fields = (
        "id", "entry_type", "amount_minor", "currency",
        "source_type", "description", "created_at",
    )
    entries = [
        {key: row[key] for key in allowed_fields if key in row}
        for row in visible_rows
    ]
    return {
        "organization_id": str(identity.organization_id),
        "entries": entries,
        "limit": limit,
        "offset": offset,
        "has_more": has_more,
        "next_offset": offset + limit if has_more else None,
    }


from dang.billing.google_play_rtdn_api import router as google_play_rtdn_router

router.include_router(google_play_rtdn_router)
