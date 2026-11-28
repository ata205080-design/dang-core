from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from dang.audio.contracts import AudioInput, SpeechSynthesisRequest
from dang.audio.runtime import AudioRuntime
from dang.integrations.supabase_identity import (
    IdentityAuthenticationError,
    IdentityAuthorizationError,
    IdentityProviderUnavailableError,
)
from dang.providers.contracts import (
    ProviderRejectedError,
    ProviderResponseInvalidError,
    ProviderUnavailableError,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/audio", tags=["audio"])
bearer = HTTPBearer(auto_error=True)


class SpeechSynthesisBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    organization_id: UUID
    text: str = Field(min_length=1, max_length=32_000)
    language: str = Field(default="auto", min_length=2, max_length=63)
    voice_name: str = Field(default="Kore", min_length=1, max_length=128)
    style_prompt: str = Field(default="", max_length=16_000)
    model_id: str | None = Field(default=None, max_length=100)
    audio_encoding: str = Field(default="LINEAR16", max_length=32)
    sample_rate_hz: int | None = Field(default=None, ge=8000, le=48000)


def get_audio_runtime(request: Request) -> AudioRuntime:
    runtime = getattr(request.app.state, "audio_runtime", None)
    if not isinstance(runtime, AudioRuntime):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Audio model services are not enabled",
        )
    return runtime


async def _authenticate_audio_request(
    request: Request,
    *,
    organization_id: UUID,
    credentials: HTTPAuthorizationCredentials,
) -> None:
    identity_provider = getattr(request.app.state, "identity_provider", None)
    if identity_provider is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Identity verification is not configured",
        )
    try:
        identity = await identity_provider.authenticate(
            access_token=credentials.credentials,
            organization_id=organization_id,
        )
        if identity.role == "viewer":
            raise IdentityAuthorizationError(
                "Audio operations require an operator-level organization role"
            )
    except IdentityAuthenticationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token",
        ) from exc
    except IdentityAuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Active organization membership is required",
        ) from exc
    except IdentityProviderUnavailableError as exc:
        logger.warning("Audio request identity verification unavailable")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Identity verification service is unavailable",
        ) from exc


async def _read_audio_body(request: Request, maximum: int) -> tuple[bytes, str]:
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared_length = int(content_length)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid content length") from exc
        if declared_length < 0 or declared_length > maximum:
            raise HTTPException(status_code=413, detail="Audio input exceeds the upload limit")

    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > maximum:
            raise HTTPException(status_code=413, detail="Audio input exceeds the upload limit")
    if not body:
        raise HTTPException(status_code=422, detail="Audio input cannot be empty")
    return bytes(body), content_type


def _provider_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ProviderUnavailableError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google audio service is temporarily unavailable",
        )
    if isinstance(exc, ProviderRejectedError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Google audio service rejected the request",
        )
    if isinstance(exc, ProviderResponseInvalidError):
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Google audio service returned an invalid response",
        )
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="Google audio service request failed",
    )


@router.post("/transcriptions")
async def transcribe_audio(
    request: Request,
    organization_id: UUID = Query(),  # noqa: B008
    language: str = Query(default="auto", min_length=2, max_length=63),
    word_timestamps: bool = Query(default=False),
    diarization: bool = Query(default=False),
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
    runtime: AudioRuntime = Depends(get_audio_runtime),  # noqa: B008
) -> dict:
    await _authenticate_audio_request(
        request,
        organization_id=organization_id,
        credentials=credentials,
    )
    content, mime_type = await _read_audio_body(request, runtime.max_upload_bytes)
    try:
        audio = AudioInput(
            data=content,
            mime_type=mime_type,
            language=language,
            enable_word_timestamps=word_timestamps,
            enable_speaker_diarization=diarization,
        )
        result = await runtime.transcribe(audio)
    except ValueError as exc:
        detail = "Unsupported audio MIME type" if "MIME type" in str(exc) else "Invalid audio request"
        raise HTTPException(status_code=422, detail=detail) from exc
    except (ProviderUnavailableError, ProviderRejectedError, ProviderResponseInvalidError) as exc:
        raise _provider_http_error(exc) from exc

    return {
        "organization_id": str(organization_id),
        "text": result.text,
        "language": result.language,
        "segments": [
            {
                "text": segment.text,
                "language": segment.language,
                "start_seconds": segment.start_seconds,
                "end_seconds": segment.end_seconds,
                "speaker_id": segment.speaker_id,
            }
            for segment in result.segments
        ],
        "provider_id": result.provider_id,
        "model_id": result.model_id,
    }


@router.post("/understanding")
async def understand_audio(
    request: Request,
    organization_id: UUID = Query(),  # noqa: B008
    prompt: str = Query(min_length=1, max_length=2000),
    language: str = Query(default="auto", min_length=2, max_length=63),
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
    runtime: AudioRuntime = Depends(get_audio_runtime),  # noqa: B008
) -> dict:
    await _authenticate_audio_request(
        request,
        organization_id=organization_id,
        credentials=credentials,
    )
    if runtime.understanding is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gemini audio understanding is not configured",
        )
    content, mime_type = await _read_audio_body(request, runtime.max_upload_bytes)
    try:
        audio = AudioInput(data=content, mime_type=mime_type, language=language)
        result = await runtime.analyze(audio, prompt)
    except ValueError as exc:
        detail = "Unsupported audio MIME type" if "MIME type" in str(exc) else "Invalid audio request"
        raise HTTPException(status_code=422, detail=detail) from exc
    except (ProviderUnavailableError, ProviderRejectedError, ProviderResponseInvalidError) as exc:
        raise _provider_http_error(exc) from exc

    return {
        "organization_id": str(organization_id),
        "analysis": result.text,
        "provider_id": result.provider_id,
        "model_id": result.model_id,
    }


@router.post("/speech")
async def synthesize_speech(
    body: SpeechSynthesisBody,
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
    runtime: AudioRuntime = Depends(get_audio_runtime),  # noqa: B008
) -> Response:
    await _authenticate_audio_request(
        request,
        organization_id=body.organization_id,
        credentials=credentials,
    )
    try:
        synthesis_request = SpeechSynthesisRequest(
            text=body.text,
            language=body.language,
            voice_name=body.voice_name,
            style_prompt=body.style_prompt,
            model_id=body.model_id or runtime.tts_model_id,
            audio_encoding=body.audio_encoding,
            sample_rate_hz=body.sample_rate_hz,
        )
        result = await runtime.synthesize(synthesis_request)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid Google TTS request") from exc
    except (ProviderUnavailableError, ProviderRejectedError, ProviderResponseInvalidError) as exc:
        raise _provider_http_error(exc) from exc

    return Response(
        content=result.audio,
        media_type=result.mime_type,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-DANG-Audio-Provider": result.provider_id,
            "X-DANG-Audio-Model": result.model_id,
            "X-DANG-Audio-Sample-Rate": str(result.sample_rate_hz or ""),
        },
    )
