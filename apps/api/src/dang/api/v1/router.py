"""Versioned API router assembling the existing backend endpoint modules.

The included routers retain their original prefixes, authentication dependencies,
and response contracts. Route extraction into narrower modules is intentionally
incremental so this aggregator does not introduce duplicate endpoints.
"""

from fastapi import APIRouter

from dang.api.v1.health import router as health_router

from dang.audio.api import router as voice_router
from dang.billing.api import router as billing_router
from dang.knowledge.api import router as knowledge_router
from dang.models.api import router as models_router
from dang.privacy.api import router as privacy_router
from dang.tools.approval_api import router as approvals_router

router = APIRouter()
router.include_router(health_router)
router.include_router(voice_router)
router.include_router(knowledge_router)
router.include_router(billing_router)
router.include_router(models_router)
router.include_router(privacy_router)
router.include_router(approvals_router)

__all__ = ["router"]
