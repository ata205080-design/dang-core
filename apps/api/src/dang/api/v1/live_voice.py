"""Pilot-only voice/translation sockets. No access to tools, RAG, or stored data."""
from __future__ import annotations

import asyncio
import re
from uuid import UUID

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from dang.audio.gemini_live import GeminiLiveSetup
from dang.audio.live_gateway import (
    INPUT_LIMIT, MAX_CHUNK, OUTPUT_LIMIT, LiveCapacityError, LiveProtocolError,
    RawLiveSocket, audio_payload, extract_audio, receive_json, send_json,
)
from dang.integrations.supabase_identity import (
    IdentityAuthenticationError, IdentityAuthorizationError,
)

router = APIRouter()
_BEARER = re.compile(r"Bearer ([A-Za-z0-9._~-]{1,8192})", re.IGNORECASE)
_ALLOWED_ROLES = frozenset({"owner", "admin", "manager", "operator"})


class ClientProtocolError(RuntimeError):
    pass


async def _write_to_provider(ws: WebSocket, upstream: RawLiveSocket):
    sent = 0
    frames = 0
    has_audio_since_pause = False
    while True:
        event = await ws.receive()
        if event["type"] == "websocket.disconnect":
            return "disconnected"
        data = event.get("bytes")
        if data is not None:
            frames += 1
            if frames > 3000:
                raise ClientProtocolError
            sent += len(data)
            if not 0 < len(data) <= MAX_CHUNK or len(data) % 2 or sent > INPUT_LIMIT:
                raise ClientProtocolError
            await send_json(upstream, audio_payload(data))
            has_audio_since_pause = True
        elif event.get("text") == "end" and has_audio_since_pause:
            await send_json(upstream, {"realtimeInput": {"audioStreamEnd": True}})
            has_audio_since_pause = False
        else:
            raise ClientProtocolError


async def _read_from_provider(ws: WebSocket, upstream: RawLiveSocket):
    received = 0
    while True:
        event = await receive_json(upstream)
        if "toolCall" in event:
            raise LiveProtocolError("Tools are disabled in the pilot")
        if "goAway" in event:
            return
        interrupted, chunks = extract_audio(event)
        if interrupted:
            await ws.send_json({"type": "interrupted"})
        for audio in chunks:
            received += len(audio)
            if received > OUTPUT_LIMIT:
                raise LiveProtocolError("Audio budget exhausted")
            await ws.send_bytes(audio)


@router.websocket("/v1/voice/live")
async def live_voice(ws: WebSocket):
    runtime = ws.app.state.runtime
    gateway = runtime.live_gateway
    token = _BEARER.fullmatch(ws.headers.get("authorization", ""))
    try:
        org = UUID(ws.query_params.get("organization_id", ""))
        if (
            ws.query_params.get("consent") != "voice-v1"
            or token is None or org not in gateway.allowed_orgs
        ):
            raise ValueError
        setup = GeminiLiveSetup(
            ws.query_params.get("mode", ""), ws.query_params.get("target_language"),
        ).upstream_setup()
        async with asyncio.timeout(5):
            identity = await runtime.identity_provider.authenticate(
                access_token=token.group(1), organization_id=org,
            )
        if identity.organization_id != org or identity.role not in _ALLOWED_ROLES:
            raise ValueError
    except (ValueError, IdentityAuthenticationError, IdentityAuthorizationError):
        await ws.close(code=1008)
        return
    except Exception:
        await ws.close(code=1011)
        return
    try:
        with gateway.reserve(org):
            await ws.accept()
            async with asyncio.timeout(75):
                async with gateway.connect() as upstream:
                    async with asyncio.timeout(8):
                        await send_json(upstream, setup)
                        ack = await receive_json(upstream)
                        if not isinstance(ack.get("setupComplete"), dict):
                            raise LiveProtocolError("Live audio setup was not confirmed")
                    await ws.send_json({"type": "ready", "sample_rate_hz": 24000})
                    tasks = [
                        asyncio.create_task(_write_to_provider(ws, upstream)),
                        asyncio.create_task(_read_from_provider(ws, upstream)),
                    ]
                    try:
                        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    finally:
                        for task in tasks:
                            if not task.done():
                                task.cancel()
                        outcomes = await asyncio.gather(*tasks, return_exceptions=True)
                    if outcomes[0] == "disconnected":
                        return
                    for result in outcomes:
                        if isinstance(result, Exception):
                            raise result
    except LiveCapacityError:
        await ws.close(code=1013)
        return
    except ClientProtocolError:
        await ws.close(code=1008)
        return
    except WebSocketDisconnect:
        return
    except Exception:
        await ws.close(code=1011)
        return
    await ws.close()
