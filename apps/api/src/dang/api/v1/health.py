"""Non-sensitive liveness endpoint for the DANG API."""

from fastapi import APIRouter

router = APIRouter(prefix="/health", tags=["system"])


@router.get("")
async def health() -> dict[str, str]:
    """Report process liveness only; do not imply dependency readiness."""
    return {"status": "ok", "service": "dang-core-api"}
