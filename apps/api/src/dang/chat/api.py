from __future__ import annotations

import asyncio
import json
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from dang.chat.auth import (
    ChatAuthenticationError,
    ChatAuthenticationUnavailableError,
    ChatAuthorizationError,
    ChatMembershipUnavailableError,
    ChatQuotaExceededError,
    ChatQuotaUnavailableError,
)
from dang.chat.gemini_stream import GeminiStreamError


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=4000)
    organization_id: UUID
    language: str = Field(
        default="en",
        min_length=2,
        max_length=16,
        pattern=r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$",
    )


class InMemoryChatQuota:
    """Development-only process-local sliding-window quota."""

    def __init__(self, *, requests_per_minute: int = 20) -> None:
        if requests_per_minute < 0:
            raise ValueError("requests_per_minute must not be negative")
        self._limit = requests_per_minute
        self._events: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._lock = asyncio.Lock()

    async def check(self, user_id: str, organization_id: str) -> None:
        key = (organization_id, user_id)
        now = time.monotonic()
        async with self._lock:
            events = self._events[key]
            while events and now - events[0] >= 60:
                events.popleft()
            if len(events) >= self._limit:
                raise ChatQuotaExceededError("Chat request quota exceeded")
            events.append(now)


def build_chat_router(*, verifier: Any, memberships: Any, quota: Any, gemini: Any) -> APIRouter:
    router = APIRouter()
    @router.post("/v1/chat")
    async def chat(
        body: ChatRequest,
        request: Request,
    ):
        authorization = request.headers.get("authorization", "")
        scheme, separator, token = authorization.partition(" ")
        if not separator or scheme.lower() != "bearer" or not token.strip():
            raise HTTPException(status_code=401, detail="Bearer Firebase ID token required")
        try:
            uid = await verifier.verify(token.strip())
            principal = await memberships.resolve(uid, body.organization_id)
            await quota.check(principal.user_id, principal.organization_id)
        except ChatAuthenticationError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except ChatAuthenticationUnavailableError as exc:
            raise HTTPException(
                status_code=503,
                detail="Firebase token verification is temporarily unavailable",
            ) from exc
        except ChatAuthorizationError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ChatMembershipUnavailableError as exc:
            raise HTTPException(
                status_code=503,
                detail="Database membership verification is temporarily unavailable",
            ) from exc
        except ChatQuotaExceededError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except ChatQuotaUnavailableError as exc:
            raise HTTPException(status_code=503, detail="Chat quota service is unavailable") from exc

        async def events() -> AsyncIterator[str]:
            try:
                async for chunk in gemini.stream(body.message, language=body.language):
                    yield "event: delta\ndata: " + json.dumps({"text": chunk}) + "\n\n"
                yield "event: done\ndata: {}\n\n"
            except GeminiStreamError:
                yield "event: error\ndata: " + json.dumps(
                    {"message": "Generation temporarily failed"}
                ) + "\n\n"

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "X-Accel-Buffering": "no",
            },
        )

    return router
