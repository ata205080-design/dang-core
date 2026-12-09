"""Private staff-to-staff text channel. No model or customer integration."""
from datetime import datetime
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from dang.api.v1.agent import agent_bearer, authenticate_staff
from dang.core.dependencies import get_runtime

router = APIRouter(prefix="/v1/staff/messages", tags=["staff messaging"])
StaffBearer = Annotated[HTTPAuthorizationCredentials | None, Depends(agent_bearer)]


class SendMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organization_id: UUID
    recipient_id: UUID
    request_id: UUID
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class Message(BaseModel):
    id: UUID
    organization_id: UUID
    sender_id: UUID
    recipient_id: UUID
    body: str
    created_at: datetime
    read_at: datetime | None = None


class MessagePage(BaseModel):
    messages: list[Message]
    next_before: UUID | None


async def _staff(request: Request, org: UUID, credentials: StaffBearer):
    identity = await authenticate_staff(request, organization_id=org, credentials=credentials)
    if identity.organization_id != org or identity.role not in {"owner", "admin", "manager", "operator"}:
        raise HTTPException(403, "Staff messaging requires active staff membership")
    return identity


async def _rpc(request: Request, function: str, data: dict):
    try:
        # Never pass a mobile token to the service-only RPC. The actor is supplied
        # exclusively by the verified FastAPI identity above.
        return await get_runtime(request).supabase_rest.rpc(function, data)
    except httpx.HTTPStatusError as exc:
        status_code = exc.response.status_code
        if status_code in (400, 403, 409):
            try:
                code = exc.response.json().get("code")
            except (ValueError, AttributeError):
                code = None
            if code == "42501":
                raise HTTPException(403, "Message participants unavailable") from None
            if code == "23505":
                raise HTTPException(409, "Request ID already used for a different message") from None
            if code == "22023":
                raise HTTPException(422, "Invalid message or cursor") from None
        raise HTTPException(503, "Staff messaging is unavailable") from None
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, "Staff messaging is unavailable") from None


@router.post("", response_model=Message, status_code=201)
async def send_message(request: Request, response: Response, body: SendMessage, credentials: StaffBearer):
    identity = await _staff(request, body.organization_id, credentials)
    if body.recipient_id == identity.user_id or "\x00" in body.body:
        raise HTTPException(422, "Invalid recipient or message")
    data = await _rpc(request, "dang_send_staff_dm", {
        "p_org": str(body.organization_id), "p_sender": str(identity.user_id),
        "p_recipient": str(body.recipient_id), "p_request": str(body.request_id), "p_body": body.body,
    })
    try:
        row = Message.model_validate(data)
        if row.organization_id != body.organization_id or row.sender_id != identity.user_id or row.recipient_id != body.recipient_id:
            raise ValueError
    except (ValidationError, ValueError):
        raise HTTPException(503, "Staff messaging is unavailable") from None
    response.headers["Cache-Control"] = "no-store"
    return row


@router.get("", response_model=MessagePage)
async def list_messages(
    request: Request, response: Response, organization_id: UUID, credentials: StaffBearer,
    peer_id: UUID | None = None, limit: Annotated[int, Query(ge=1, le=100)] = 25,
    before: UUID | None = None,
):
    identity = await _staff(request, organization_id, credentials)
    if peer_id == identity.user_id:
        raise HTTPException(422, "Invalid peer")
    data = await _rpc(request, "dang_list_staff_dm", {
        "p_org": str(organization_id), "p_actor": str(identity.user_id),
        "p_peer": str(peer_id) if peer_id else None, "p_limit": limit,
        "p_before": str(before) if before else None,
    })
    try:
        if not isinstance(data, list) or len(data) > limit:
            raise ValueError
        rows = [Message.model_validate(row) for row in data]
        for row in rows:
            participants = {row.sender_id, row.recipient_id}
            if row.organization_id != organization_id or identity.user_id not in participants or (peer_id and peer_id not in participants):
                raise ValueError
    except (ValidationError, ValueError):
        raise HTTPException(503, "Staff messaging is unavailable") from None
    response.headers["Cache-Control"] = "no-store"
    return MessagePage(messages=rows, next_before=rows[-1].id if len(rows) == limit else None)


class StaffContact(BaseModel):
    user_id: UUID
    display_name: str | None


class InboxProfile(BaseModel):
    user_id: UUID
    organization_id: UUID
    contacts: list[StaffContact]
    unread_count: int = Field(ge=0)
    next_after: UUID | None


@router.get("/inbox", response_model=InboxProfile)
async def inbox_profile(
    request: Request, response: Response, organization_id: UUID, credentials: StaffBearer,
    limit: Annotated[int, Query(ge=1, le=100)] = 25, after: UUID | None = None,
):
    actor = await _staff(request, organization_id, credentials)
    data = await _rpc(request, "dang_staff_dm_inbox", {
        "p_org": str(organization_id), "p_actor": str(actor.user_id),
        "p_limit": limit, "p_after": str(after) if after else None,
    })
    try:
        if not isinstance(data, dict) or type(data.get("unread_count")) is not int:
            raise ValueError
        raw = data.get("contacts")
        if not isinstance(raw, list) or len(raw) > limit:
            raise ValueError
        contacts = [StaffContact.model_validate(row) for row in raw]
        if (
            any(x.user_id == actor.user_id for x in contacts)
            or (after and any(x.user_id <= after for x in contacts))
            or len({x.user_id for x in contacts}) != len(contacts)
            or any(b.user_id <= a.user_id for a, b in zip(contacts, contacts[1:]))
        ):
            raise ValueError
        profile = InboxProfile(
            user_id=actor.user_id, organization_id=organization_id, contacts=contacts,
            unread_count=data["unread_count"], next_after=contacts[-1].user_id if len(contacts) == limit else None,
        )
    except (ValidationError, ValueError):
        raise HTTPException(503, "Staff messaging is unavailable") from None
    response.headers["Cache-Control"] = "no-store"
    return profile


@router.post("/{message_id}/read", status_code=204)
async def acknowledge_message(
    request: Request, message_id: UUID, organization_id: UUID, credentials: StaffBearer,
):
    actor = await _staff(request, organization_id, credentials)
    changed = await _rpc(request, "dang_acknowledge_staff_dm", {
        "p_org": str(organization_id), "p_actor": str(actor.user_id), "p_message": str(message_id),
    })
    if changed is False:
        raise HTTPException(404, "Message not found")
    if changed is not True:
        raise HTTPException(503, "Staff messaging is unavailable")
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
