from __future__ import annotations

import logging
import os
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from dang.audio.runtime import AudioRuntime
from dang.integrations.supabase_identity import (
    IdentityAuthenticationError,
    IdentityAuthorizationError,
    IdentityProviderUnavailableError,
)
from dang.models.catalog import GoogleModelCatalogService
from dang.models.execution import lifecycle_allows_execution

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/models", tags=["models"])
bearer = HTTPBearer(auto_error=True)


@router.get("/catalog")
async def list_model_catalog(
    request: Request,
    organization_id: UUID = Query(),  # noqa: B008
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
) -> dict:
    identity_provider = getattr(request.app.state, "identity_provider", None)
    if identity_provider is None:
        raise HTTPException(status_code=503, detail="Identity verification is not configured")
    try:
        identity = await identity_provider.authenticate(
            access_token=credentials.credentials,
            organization_id=organization_id,
        )
        if identity.role not in {"owner", "admin", "manager"}:
            raise IdentityAuthorizationError("Model catalog access requires a manager role")
    except IdentityAuthenticationError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired access token") from exc
    except IdentityAuthorizationError as exc:
        raise HTTPException(
            status_code=403,
            detail="Manager-level organization access is required",
        ) from exc
    except IdentityProviderUnavailableError as exc:
        logger.warning("Model catalog identity verification unavailable")
        raise HTTPException(
            status_code=502,
            detail="Identity verification service is unavailable",
        ) from exc

    service: GoogleModelCatalogService | None = None
    try:
        service = GoogleModelCatalogService(
            api_key=(
                os.getenv("GEMINI_API_KEY", "").strip()
                or os.getenv("DANG_LLM_GEMINI_API_KEY", "").strip()
            ),
            project_id=os.getenv("GOOGLE_CLOUD_PROJECT", ""),
            region=os.getenv("GOOGLE_CLOUD_MODEL_CATALOG_LOCATION", "us-central1"),
        )
        if not service.api_key and not service.project_id:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Google model catalog is not configured",
            )
        catalog = await service.list_catalog()
        audio_runtime = getattr(request.app.state, "audio_runtime", None)
        registry = (
            audio_runtime.execution_registry()
            if isinstance(audio_runtime, AudioRuntime)
            else None
        )
        preview_raw = os.getenv(
            "DANG_LLM_GEMINI_PREVIEW_MODELS_ENABLED",
            "false",
        ).strip().lower()
        if preview_raw not in {"true", "false"}:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Gemini preview model setting must be true or false",
            )
        allow_preview = preview_raw == "true"
        for model in catalog["models"]:
            tasks = set(
                registry.capabilities_for(
                    surface=model["surface"],
                    model_id=model["id"],
                )
                if registry is not None
                else []
            )
            if model["surface"] == "gemini_developer_api":
                knowledge_runtime = getattr(
                    request.app.state,
                    "knowledge_runtime",
                    None,
                )
                ingestion = getattr(knowledge_runtime, "ingestion", None)
                embedding_provider = getattr(ingestion, "_embeddings", None)
                if (
                    "embeddings" in model.get("capabilities", [])
                    and getattr(embedding_provider, "model", None) == model["id"]
                ):
                    tasks.add("embeddings")
                language_detector = getattr(ingestion, "_language_detector", None)
                if (
                    "generate_content" in model.get("capabilities", [])
                    and getattr(language_detector, "model", None) == model["id"]
                ):
                    tasks.add("language_detection")
            if (
                model["surface"] == "gemini_developer_api"
                and "generate_content" in model.get("capabilities", [])
            ):
                model_router = getattr(request.app.state, "model_router", None)
                providers = getattr(model_router, "_providers", {})
                for provider in providers.values():
                    capabilities = getattr(provider, "capabilities", None)
                    if (
                        capabilities is not None
                        and capabilities.provider_id.startswith("gemini")
                        and capabilities.model_id == model["id"]
                        and (
                            "planning" in capabilities.supported_tasks
                            or "response" in capabilities.supported_tasks
                            or "*" in capabilities.supported_tasks
                        )
                    ):
                        tasks.add("generate_content")
                        break
            if not lifecycle_allows_execution(
                model.get("lifecycle_status", "unspecified"),
                allow_preview=allow_preview,
            ):
                tasks.clear()
            model["registered_execution_tasks"] = sorted(tasks)
            model["execution_eligible"] = bool(tasks)
        return catalog
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Google model catalog discovery failed", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Google model catalog is temporarily unavailable",
        ) from exc
    finally:
        if service is not None:
            await service.close()
