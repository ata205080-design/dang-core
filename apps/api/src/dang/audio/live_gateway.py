"""Bounded, server-authenticated Gemini Live transport for the isolated pilot."""
from __future__ import annotations

import base64
import binascii
import json
import os
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, contextmanager
from typing import Protocol
from uuid import UUID

LIVE_URL = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)
INPUT_LIMIT = 32_000 * 60  # 60 s of 16 kHz, mono PCM16.
OUTPUT_LIMIT = 48_000 * 60  # 60 s of 24 kHz, mono PCM16.
MAX_CHUNK = 8192
MAX_EVENT = 262_144


class RawLiveSocket(Protocol):
    async def send(self, message: str) -> None: ...
    async def recv(self) -> str | bytes: ...


class LiveProtocolError(RuntimeError):
    """Fixed-message upstream protocol failure."""


class LiveCapacityError(RuntimeError):
    """This process cannot admit another pilot session."""


class LiveGateway:
    def __init__(
        self, connect: Callable[[], AbstractAsyncContextManager[RawLiveSocket]],
        *, allowed_orgs: frozenset[UUID],
    ) -> None:
        if not allowed_orgs:
            raise ValueError("A non-empty Live pilot organization allowlist is required")
        self.connect = connect
        self.allowed_orgs = allowed_orgs
        self._active: set[UUID] = set()

    @contextmanager
    def reserve(self, org: UUID):
        if org in self._active or len(self._active) >= 4:
            raise LiveCapacityError("Live pilot is at capacity")
        self._active.add(org)
        try:
            yield
        finally:
            self._active.remove(org)


def configured_live_gateway() -> LiveGateway | None:
    enabled = os.getenv("DANG_GEMINI_LIVE_PILOT_ENABLED", "false").strip().lower()
    if enabled == "false":
        return None
    if enabled != "true":
        raise RuntimeError("DANG_GEMINI_LIVE_PILOT_ENABLED must be true or false")

    key = os.getenv("DANG_GEMINI_LIVE_PILOT_API_KEY", "").strip()
    raw_orgs = os.getenv("DANG_GEMINI_LIVE_PILOT_ORGANIZATIONS", "")
    try:
        orgs = frozenset(UUID(value.strip()) for value in raw_orgs.split(",") if value.strip())
    except ValueError:
        raise RuntimeError("The Live pilot organization allowlist must contain UUIDs") from None
    if not 1 <= len(orgs) <= 10:
        raise RuntimeError("Configure 1 to 10 organizations explicitly for the Live pilot")
    if not key:
        raise RuntimeError("A dedicated Gemini Live pilot API key is required")
    try:
        from websockets.asyncio.client import connect
    except ImportError as exc:
        raise RuntimeError("Install the [live] extra to enable this pilot") from exc

    class FixedDestination(connect):
        def process_redirect(self, exc: Exception) -> Exception:
            return exc  # Never forward a provider credential to a redirect destination.

    return LiveGateway(lambda: FixedDestination(
        LIVE_URL, additional_headers={"x-goog-api-key": key},
        open_timeout=5, close_timeout=2, max_size=MAX_EVENT, max_queue=8,
        compression=None,
    ), allowed_orgs=orgs)


async def send_json(socket: RawLiveSocket, message: dict) -> None:
    await socket.send(json.dumps(message, separators=(",", ":")))


async def receive_json(socket: RawLiveSocket) -> dict:
    try:
        raw = await socket.recv()
        if len(raw) > MAX_EVENT:
            raise ValueError
        body = json.loads(raw)
        if not isinstance(body, dict) or "error" in body:
            raise ValueError
        return body
    except (ValueError, RecursionError):
        raise LiveProtocolError("The live audio provider sent an invalid event") from None


def audio_payload(data: bytes) -> dict:
    return {"realtimeInput": {"audio": {
        "mimeType": "audio/pcm;rate=16000", "data": base64.b64encode(data).decode("ascii"),
    }}}


def extract_audio(event: dict) -> tuple[bool, list[bytes]]:
    content = event.get("serverContent")
    if not isinstance(content, dict):
        return False, []
    if content.get("interrupted") is True:
        return True, []
    turn = content.get("modelTurn")
    if not isinstance(turn, dict) or not isinstance(turn.get("parts"), list):
        return False, []
    audio = []
    for part in turn["parts"]:
        item = part.get("inlineData") if isinstance(part, dict) else None
        if not isinstance(item, dict):
            continue
        if item.get("mimeType") not in {"audio/pcm;rate=24000", "audio/pcm"}:
            continue
        encoded = item.get("data")
        try:
            decoded = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError, TypeError):
            raise LiveProtocolError("The live audio provider sent invalid audio") from None
        if len(decoded) % 2:
            raise LiveProtocolError("The live audio provider sent invalid PCM data")
        if decoded:
            audio.append(decoded)
    return False, audio
