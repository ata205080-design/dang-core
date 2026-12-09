"""Authenticated voice turns through the same staff AgentCore and approval path."""
from __future__ import annotations

import asyncio
import base64
import io
import re
import wave
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.security import HTTPAuthorizationCredentials

from dang.api.v1.agent import agent_bearer, authenticate_staff, execute_staff_turn
from dang.api.v1.contracts import AgentRunBody
from dang.audio.contracts import AudioInput, SpeechSynthesisRequest
from dang.core.dependencies import get_runtime

router = APIRouter()
MAX_AUDIO = 2_000_000
MAX_AUDIO_SECONDS = 40
LANGUAGE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8}){0,2}$")


async def _read_pcm_wav(request: Request) -> bytes:
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() not in {
        "audio/wav", "audio/x-wav"
    }:
        raise HTTPException(status_code=415, detail="PCM WAV required")
    buf = bytearray()
    async for chunk in request.stream():
        if len(buf) + len(chunk) > MAX_AUDIO:
            raise HTTPException(status_code=413, detail="Voice upload exceeds the size limit")
        buf.extend(chunk)
    try:
        with wave.open(io.BytesIO(buf), "rb") as wav:
            frames, rate = wav.getnframes(), wav.getframerate()
            if (
                wav.getnchannels() != 1 or wav.getsampwidth() != 2 or rate not in {16000, 24000}
                or not 1 <= frames <= rate * MAX_AUDIO_SECONDS
                or len(wav.readframes(frames)) != frames * 2
            ):
                raise ValueError
    except (wave.Error, EOFError, ValueError):
        raise HTTPException(status_code=422, detail="Invalid or unsupported PCM WAV") from None
    return bytes(buf)


@router.post("/v1/voice/turn", tags=["voice"])
async def voice_turn(
    request: Request,
    response: Response,
    organization_id: UUID,
    request_id: UUID,
    language: Annotated[str, Query(min_length=2, max_length=20)] = "fa",
    conversation_id: UUID | None = None,
    credentials: HTTPAuthorizationCredentials | None = Depends(agent_bearer),  # noqa: B008
) -> dict:
    runtime = get_runtime(request)
    voice = runtime.staff_voice
    if voice is None or runtime.agent_core is None:
        raise HTTPException(status_code=503, detail="Staff voice service is not configured")
    if not LANGUAGE.fullmatch(language):
        raise HTTPException(status_code=422, detail="Unsupported language tag")
    if credentials is None:
        raise HTTPException(status_code=401, detail="Bearer access token is required")
    identity = await authenticate_staff(
        request, organization_id=organization_id, credentials=credentials
    )
    if identity.organization_id != organization_id or identity.role == "viewer":
        raise HTTPException(status_code=403, detail="Voice requires an operator-level role")
    audio = await _read_pcm_wav(request)
    try:
        async with asyncio.timeout(25):
            transcript = (await voice.stt.transcribe(AudioInput(
                data=audio, mime_type="audio/wav", language=language
            ))).text.strip()
    except Exception:
        raise HTTPException(status_code=502, detail="Transcription is unavailable") from None
    if not 1 <= len(transcript) <= 8000:
        raise HTTPException(status_code=422, detail="No usable speech was detected")

    result = await execute_staff_turn(
        request, AgentRunBody(
            organization_id=organization_id, message=transcript, language=language,
            conversation_id=conversation_id, request_id=request_id,
        ), identity=identity, access_token=credentials.credentials,
    )

    output = None
    answer = result.get("response")
    if (
        voice.tts is not None and result.get("status") in {"completed", "awaiting_approval"}
        and isinstance(answer, str) and 1 <= len(answer) <= 6000
    ):
        try:
            async with asyncio.timeout(20):
                speech = await voice.tts.synthesize(SpeechSynthesisRequest(
                    text=answer, language=language, voice_name=voice.voice_name,
                    model_id=voice.tts_model_id,
                ))
            if speech.mime_type in {"audio/wav", "audio/mpeg"} and 0 < len(speech.audio) <= MAX_AUDIO * 2:
                output = {"mime_type": speech.mime_type, "base64": base64.b64encode(speech.audio).decode("ascii")}
        except Exception:
            # Text survives a synth failure. Never retry the underlying agent operation here.
            pass
    response.headers["Cache-Control"] = "no-store"
    return {"transcript": transcript, "turn": result, "audio": output}
