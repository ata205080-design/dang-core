import json

from fastapi import APIRouter, Depends, HTTPException, Request

from app.automation.registry import automations
from app.core.security import require_internal_api_key, require_signed_webhook

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "dang-core-api"}


@router.get("/internal/automations", dependencies=[Depends(require_internal_api_key)])
async def list_automations() -> dict[str, list[str]]:
    return {"automations": list(automations.names())}


@router.post("/internal/automations/{name}", dependencies=[Depends(require_internal_api_key)])
async def execute_automation(name: str, request: Request) -> dict:
    try:
        payload = await request.json()
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="invalid_json") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="payload_must_be_object")
    try:
        return await automations.execute(name, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/webhooks/{provider}")
async def receive_webhook(provider: str, body: bytes = Depends(require_signed_webhook)) -> dict:
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="invalid_json") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="webhook_payload_must_be_object")
    # Provider-specific handlers are registered in Python; no workflow engine is required.
    handler_name = f"webhook:{provider}"
    try:
        result = await automations.execute(handler_name, payload)
    except KeyError:
        raise HTTPException(status_code=404, detail="webhook_provider_not_configured")
    return {"accepted": True, "result": result}
