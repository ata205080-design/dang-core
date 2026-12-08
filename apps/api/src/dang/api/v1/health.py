"""Health endpoint for the DANG API."""
from fastapi import APIRouter

router = APIRouter()


@router.get("/health", tags=["system"])
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "dang-core-api"}


__all__ = ["router"]
