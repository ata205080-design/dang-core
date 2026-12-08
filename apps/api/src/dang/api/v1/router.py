"""Versioned API router aggregation.

Domain routers remain implemented beside their domain services for now. This
module provides one stable versioned composition point without changing their
paths, dependencies, or request/response contracts.
"""
from fastapi import APIRouter

from dang.billing.api import router as billing_router
from dang.knowledge.api import router as knowledge_router
from dang.api.v1.health import router as health_router
from dang.privacy.api import router as privacy_router
from dang.tools.approval_api import router as approval_router

router = APIRouter()
router.include_router(approval_router)
router.include_router(billing_router)
router.include_router(privacy_router)
router.include_router(knowledge_router)
router.include_router(health_router)

__all__ = ["router"]
