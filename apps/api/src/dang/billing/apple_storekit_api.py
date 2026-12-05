from __future__ import annotations

import base64
import binascii
import json
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from dang.billing.apple_storekit import (
    ApplePurchaseVerificationRejectedError,
    ApplePurchaseVerificationUnavailableError,
    AppleStoreKitPurchaseVerifier,
    apple_app_account_token,
)
from dang.billing.apple_storekit_notifications import AppleStoreNotificationProcessor
from dang.billing.apple_storekit_recovery import AppleSubscriptionRecoveryProcessor
from dang.billing.apple_storekit_service import (
    AppleStoreKitSubscriptionService,
    AppleSubscriptionConflictError,
    AppleSubscriptionUnavailableError,
)
from dang.integrations.supabase_identity import (
    IdentityAuthenticationError,
    IdentityAuthorizationError,
    IdentityProviderUnavailableError,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/billing/apple", tags=["billing", "apple"])
bearer = HTTPBearer(auto_error=True)


class AppleStoreKitPurchaseBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    organization_id: UUID
    signed_transaction_jws: str = Field(min_length=1, max_length=32_768)


class AppleStoreNotificationBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, populate_by_name=True)

    signed_payload: str = Field(alias="signedPayload", min_length=1, max_length=65_536)


class AppleSubscriptionRecoveryBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    organization_id: UUID
    original_transaction_id: str = Field(min_length=1, max_length=64, pattern=r"^[0-9]+$")
    dry_run: bool = True


def get_apple_storekit_subscription_service(
    request: Request,
) -> AppleStoreKitSubscriptionService | None:
    configured = getattr(request.app.state, "apple_storekit_subscription_service", None)
    if isinstance(configured, AppleStoreKitSubscriptionService):
        return configured

    settings = getattr(request.app.state, "settings", None)
    if settings is None:
        from dang.core.config import get_settings

        settings = get_settings()
    bundle_id = settings.apple_bundle_id.strip()
    roots_json = settings.apple_root_certificates_base64_json
    environment = settings.apple_app_store_environment.strip()
    raw_app_apple_id = settings.apple_app_apple_id.strip()
    try:
        app_apple_id = int(raw_app_apple_id) if raw_app_apple_id else None
    except ValueError:
        logger.error("APPLE_APP_APPLE_ID must be a positive integer")
        return None
    supabase_client = getattr(request.app.state, "supabase_rest", None)
    if not bundle_id or not roots_json or supabase_client is None:
        return None

    try:
        encoded_roots = json.loads(roots_json)
        if (
            not isinstance(encoded_roots, list)
            or not 1 <= len(encoded_roots) <= 8
            or any(not isinstance(item, str) or not item for item in encoded_roots)
        ):
            return None
        root_certificates = [
            base64.b64decode(item, validate=True)
            for item in encoded_roots
        ]
        if any(not cert or len(cert) > 32_768 for cert in root_certificates):
            return None
        verifier = AppleStoreKitPurchaseVerifier(
            bundle_id=bundle_id,
            environment=environment,
            root_certificates=root_certificates,
            app_apple_id=app_apple_id,
        )
        configured = AppleStoreKitSubscriptionService(
            client=supabase_client,
            verifier=verifier,
        )
    except (ValueError, TypeError, binascii.Error, RuntimeError, ImportError):
        logger.exception("Apple StoreKit billing configuration could not be initialized")
        return None

    request.app.state.apple_storekit_subscription_service = configured
    return configured


def get_apple_store_server_api_client(request: Request):
    """Build the official Apple Server API client only when server credentials are complete."""
    configured = getattr(request.app.state, "apple_store_server_api_client", None)
    if configured is not None:
        return configured
    settings = getattr(request.app.state, "settings", None)
    if settings is None:
        from dang.core.config import get_settings

        settings = get_settings()
    private_key = settings.apple_api_private_key.get_secret_value()
    key_id = settings.apple_api_key_id.strip()
    issuer_id = settings.apple_issuer_id.strip()
    bundle_id = settings.apple_bundle_id.strip()
    environment_name = settings.apple_app_store_environment.strip().lower()
    if not all((private_key, key_id, issuer_id, bundle_id)):
        return None
    try:
        from appstoreserverlibrary.api_client import AppStoreServerAPIClient
        from appstoreserverlibrary.models.Environment import Environment

        environment = {
            "production": Environment.PRODUCTION,
            "sandbox": Environment.SANDBOX,
        }.get(environment_name)
        if environment is None:
            return None
        configured = AppStoreServerAPIClient(
            private_key.encode("utf-8"),
            key_id,
            issuer_id,
            bundle_id,
            environment,
        )
    except (ImportError, ValueError, TypeError):
        logger.exception("Apple App Store Server API configuration could not be initialized")
        return None
    request.app.state.apple_store_server_api_client = configured
    return configured


async def _authenticate_billing_admin(request: Request, organization_id: UUID, token: str):
    identity_provider = getattr(request.app.state, "identity_provider", None)
    if identity_provider is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Billing identity provider is not configured",
        )
    try:
        identity = await identity_provider.authenticate(
            access_token=token,
            organization_id=organization_id,
        )
    except IdentityAuthenticationError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired access token") from exc
    except IdentityAuthorizationError as exc:
        raise HTTPException(status_code=403, detail="Active organization membership is required") from exc
    except IdentityProviderUnavailableError as exc:
        logger.exception("Apple billing identity verification failed")
        raise HTTPException(status_code=502, detail="Identity verification service is unavailable") from exc
    if identity.role not in {"owner", "admin"}:
        raise HTTPException(
            status_code=403,
            detail="Organization owner or admin role is required to manage subscriptions",
        )
    return identity


@router.get("/account-binding/{organization_id}")
async def get_apple_account_binding(
    organization_id: UUID,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
) -> dict[str, str]:
    identity = await _authenticate_billing_admin(
        request, organization_id, credentials.credentials
    )
    return {
        "organization_id": str(identity.organization_id),
        "app_account_token": apple_app_account_token(identity.organization_id),
    }


@router.post("/purchases", status_code=status.HTTP_200_OK)
async def activate_apple_purchase(
    body: AppleStoreKitPurchaseBody,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
) -> dict[str, object]:
    identity = await _authenticate_billing_admin(
        request, body.organization_id, credentials.credentials
    )
    service = get_apple_storekit_subscription_service(request)
    if service is None:
        raise HTTPException(
            status_code=503,
            detail="Apple StoreKit billing is not configured",
        )
    try:
        return await service.activate(
            organization_id=identity.organization_id,
            signed_transaction_jws=body.signed_transaction_jws,
            access_token=credentials.credentials,
        )
    except ApplePurchaseVerificationRejectedError as exc:
        raise HTTPException(
            status_code=422,
            detail="Apple purchase could not be verified",
        ) from exc
    except ApplePurchaseVerificationUnavailableError as exc:
        logger.exception("Apple transaction verification is unavailable")
        raise HTTPException(
            status_code=502,
            detail="Apple transaction verification is temporarily unavailable",
        ) from exc
    except AppleSubscriptionConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail="Apple subscription is already linked to another organization",
        ) from exc
    except AppleSubscriptionUnavailableError as exc:
        logger.exception("Apple subscription activation failed")
        raise HTTPException(
            status_code=502,
            detail="Apple billing is temporarily unavailable",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid Apple purchase request") from exc

@router.post("/notifications", status_code=status.HTTP_204_NO_CONTENT)
async def receive_apple_store_notification(
    request: Request,
) -> Response:
    """Verify and reconcile App Store Server Notifications V2."""
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared_size = int(content_length)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid request size") from exc
        if declared_size < 1 or declared_size > 65_536:
            raise HTTPException(status_code=413, detail="Apple notification is too large")

    raw_body = bytearray()
    async for chunk in request.stream():
        if len(raw_body) + len(chunk) > 65_536:
            raise HTTPException(status_code=413, detail="Apple notification is too large")
        raw_body.extend(chunk)
    if not raw_body:
        raise HTTPException(status_code=400, detail="Apple notification is empty")
    try:
        body = AppleStoreNotificationBody.model_validate_json(bytes(raw_body))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid Apple notification envelope") from exc

    service = get_apple_storekit_subscription_service(request)
    client = getattr(request.app.state, "supabase_rest", None)
    if service is None or client is None:
        raise HTTPException(
            status_code=503,
            detail="Apple StoreKit notification processing is not configured",
        )
    processor = getattr(request.app.state, "apple_store_notification_processor", None)
    if not isinstance(processor, AppleStoreNotificationProcessor):
        processor = AppleStoreNotificationProcessor(
            verifier=service.verifier,
            subscriptions=service,
            client=client,
        )
        request.app.state.apple_store_notification_processor = processor

    try:
        await processor(body.signed_payload)
    except ApplePurchaseVerificationRejectedError as exc:
        raise HTTPException(status_code=400, detail="Invalid Apple server notification") from exc
    except (ApplePurchaseVerificationUnavailableError, AppleSubscriptionUnavailableError) as exc:
        logger.exception("Apple server notification processing failed")
        raise HTTPException(
            status_code=503,
            detail="Apple notification processing is temporarily unavailable",
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/recover", status_code=status.HTTP_200_OK)
async def recover_apple_subscription(
    body: AppleSubscriptionRecoveryBody,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
) -> dict[str, object]:
    """Reconcile a previously bound Apple subscription with Apple's signed status API."""
    identity = await _authenticate_billing_admin(
        request, body.organization_id, credentials.credentials
    )
    service = get_apple_storekit_subscription_service(request)
    api_client = get_apple_store_server_api_client(request)
    client = getattr(request.app.state, "supabase_rest", None)
    if service is None or api_client is None or client is None:
        raise HTTPException(
            status_code=503,
            detail="Apple subscription recovery is not configured",
        )
    settings = getattr(request.app.state, "settings", None)
    if settings is None:
        from dang.core.config import get_settings

        settings = get_settings()
    expected_environment = (
        "Production"
        if settings.apple_app_store_environment.strip().lower() == "production"
        else "Sandbox"
    )
    processor = AppleSubscriptionRecoveryProcessor(
        api_client=api_client,
        verifier=service.verifier,
        subscriptions=service,
        client=client,
        expected_bundle_id=settings.apple_bundle_id.strip(),
        expected_environment=expected_environment,
    )
    try:
        return await processor(
            organization_id=identity.organization_id,
            original_transaction_id=body.original_transaction_id,
            dry_run=body.dry_run,
        )
    except ApplePurchaseVerificationRejectedError as exc:
        raise HTTPException(
            status_code=422,
            detail="Apple subscription could not be safely reconciled",
        ) from exc
    except ApplePurchaseVerificationUnavailableError as exc:
        logger.exception("Apple signed status verification is unavailable")
        raise HTTPException(
            status_code=502,
            detail="Apple subscription recovery is temporarily unavailable",
        ) from exc
    except AppleSubscriptionUnavailableError as exc:
        logger.exception("Apple subscription recovery failed")
        raise HTTPException(
            status_code=502,
            detail="Apple subscription recovery is temporarily unavailable",
        ) from exc
