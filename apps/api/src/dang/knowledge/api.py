from __future__ import annotations

import hashlib
import logging
import mimetypes
from typing import Annotated
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from dang.knowledge.runtime import KnowledgeRuntime

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/knowledge", tags=["knowledge"])
bearer = HTTPBearer(auto_error=True)


class KnowledgeSearchBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    organization_id: UUID
    query: str = Field(min_length=1, max_length=4000)
    limit: int = Field(default=8, ge=1, le=50)
    document_id: UUID | None = None


def get_knowledge_runtime(request: Request) -> KnowledgeRuntime:
    runtime = getattr(request.app.state, "knowledge_runtime", None)
    if not isinstance(runtime, KnowledgeRuntime):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Knowledge service is not configured",
        )
    return runtime


def _resolve_content_type(filename: str, declared_content_type: str | None) -> str:
    declared = (declared_content_type or "").split(";", 1)[0].strip().lower()
    guessed = mimetypes.guess_type(filename)[0]
    if declared in {"", "application/octet-stream"} and guessed:
        return guessed
    return declared or guessed or "application/octet-stream"


def _validate_filename(filename: str) -> str:
    if (
        not filename
        or filename in {".", ".."}
        or len(filename) > 255
        or "/" in filename
        or "\\" in filename
        or "\x00" in filename
    ):
        raise HTTPException(status_code=422, detail="Invalid document filename")
    return filename


async def _read_limited_body(request: Request, maximum: int) -> bytes:
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared_length = int(content_length)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid content length") from exc
        if declared_length < 0 or declared_length > maximum:
            raise HTTPException(status_code=413, detail="Document exceeds upload size limit")

    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > maximum:
            raise HTTPException(status_code=413, detail="Document exceeds upload size limit")
    if not body:
        raise HTTPException(status_code=422, detail="Document content cannot be empty")
    return bytes(body)


async def _mark_failed(runtime: KnowledgeRuntime, document_id: UUID, access_token: str) -> None:
    try:
        await runtime.repository.fail_document_ingestion(
            document_id=document_id,
            access_token=access_token,
        )
    except (httpx.HTTPError, ValueError):
        logger.exception("Failed to mark knowledge document as failed")


async def _process_document(
    runtime: KnowledgeRuntime,
    *,
    document_id: UUID,
    filename: str,
    content: bytes,
    content_type: str,
    access_token: str,
) -> dict:
    try:
        organization_id = await runtime.repository.begin_document_ingestion(
            document_id=document_id,
            access_token=access_token,
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            raise HTTPException(status_code=401, detail="Invalid or expired access token") from exc
        if exc.response.status_code == 403:
            raise HTTPException(status_code=403, detail="Knowledge document permission denied") from exc
        if exc.response.status_code == 404:
            raise HTTPException(status_code=404, detail="Knowledge document not found") from exc
        raise HTTPException(status_code=502, detail="Knowledge database request failed") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="Knowledge database request failed") from exc

    try:
        result = await runtime.ingestion.ingest(
            organization_id=organization_id,
            document_id=document_id,
            filename=filename,
            content=content,
            content_type=content_type,
            access_token=access_token,
        )
        return {
            "organization_id": str(result.organization_id),
            "document_id": str(result.document_id),
            "chunk_count": result.chunk_count,
            "embedding_dimensions": result.embedding_dimensions,
            "language_tags": list(result.language_tags),
            "status": "ready",
        }
    except ValueError as exc:
        await _mark_failed(runtime, document_id, access_token)
        raise HTTPException(status_code=422, detail="Document could not be processed") from exc
    except httpx.HTTPError as exc:
        await _mark_failed(runtime, document_id, access_token)
        raise HTTPException(status_code=502, detail="Knowledge provider request failed") from exc
    except Exception as exc:
        await _mark_failed(runtime, document_id, access_token)
        logger.exception("Knowledge ingestion failed")
        raise HTTPException(status_code=502, detail="Knowledge ingestion failed") from exc


@router.post("/documents", status_code=202)
async def create_and_ingest_knowledge_document(
    request: Request,
    organization_id: Annotated[UUID, Query()],
    filename: Annotated[str, Query(min_length=1, max_length=255)],
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
    runtime: KnowledgeRuntime = Depends(get_knowledge_runtime),  # noqa: B008
) -> dict:
    safe_filename = _validate_filename(filename)
    if runtime.queue is None:
        raise HTTPException(status_code=503, detail="Knowledge ingestion queue is unavailable")
    content = await _read_limited_body(request, runtime.max_upload_bytes)
    access_token = credentials.credentials
    content_type = _resolve_content_type(
        safe_filename,
        request.headers.get("content-type"),
    )
    document_id = uuid4()
    object_path = f"{organization_id}/{document_id}/{safe_filename}"

    try:
        await runtime.repository.upload_document_file(
            object_path=object_path,
            content=content,
            content_type=content_type,
            access_token=access_token,
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in {401, 403}:
            raise HTTPException(status_code=403, detail="Knowledge storage permission denied") from exc
        raise HTTPException(status_code=502, detail="Knowledge storage upload failed") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="Knowledge storage upload failed") from exc

    try:
        await runtime.repository.create_document(
            organization_id=organization_id,
            document_id=document_id,
            title=safe_filename,
            source_uri=object_path,
            content_hash=hashlib.sha256(content).hexdigest(),
            metadata={
                "filename": safe_filename,
                "content_type": content_type,
                "size_bytes": len(content),
            },
            access_token=access_token,
        )
    except Exception as exc:
        try:
            await runtime.repository.delete_document_file(
                object_path=object_path,
                access_token=access_token,
            )
        except (httpx.HTTPError, ValueError):
            logger.exception("Failed to remove orphaned knowledge object")
        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 403:
            raise HTTPException(status_code=403, detail="Knowledge document permission denied") from exc
        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 409:
            raise HTTPException(
                status_code=409, detail="A document with identical content already exists"
            ) from exc
        raise HTTPException(status_code=502, detail="Knowledge document creation failed") from exc

    try:
        job_id = await runtime.queue.enqueue(
            organization_id=organization_id,
            document_id=document_id,
            access_token=access_token,
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in {401, 403}:
            raise HTTPException(status_code=403, detail="Knowledge document permission denied") from exc
        if exc.response.status_code == 404:
            raise HTTPException(status_code=404, detail="Knowledge document not found") from exc
        raise HTTPException(
            status_code=502,
            detail={
                "message": "Knowledge ingestion queue request failed",
                "document_id": str(document_id),
                "status": "pending",
            },
        ) from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(
            status_code=502,
            detail={
                "message": "Knowledge ingestion queue request failed",
                "document_id": str(document_id),
                "status": "pending",
            },
        ) from exc
    return {
        "organization_id": str(organization_id),
        "document_id": str(document_id),
        "job_id": str(job_id),
        "status": "queued",
        "source_uri": object_path,
        "size_bytes": len(content),
    }


@router.post("/documents/{document_id}/ingest")
async def ingest_knowledge_document(
    document_id: UUID,
    request: Request,
    filename: str = Query(min_length=1, max_length=255),
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
    runtime: KnowledgeRuntime = Depends(get_knowledge_runtime),  # noqa: B008
) -> dict:
    safe_filename = _validate_filename(filename)
    content = await _read_limited_body(request, runtime.max_upload_bytes)
    content_type = (
        request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        or mimetypes.guess_type(safe_filename)[0]
        or "application/octet-stream"
    )
    return await _process_document(
        runtime,
        document_id=document_id,
        filename=safe_filename,
        content=content,
        content_type=content_type,
        access_token=credentials.credentials,
    )


@router.get("/documents/{document_id}/status")
async def get_knowledge_document_status(
    document_id: UUID,
    organization_id: Annotated[UUID, Query()],
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
    runtime: KnowledgeRuntime = Depends(get_knowledge_runtime),  # noqa: B008
) -> dict:
    try:
        return await runtime.repository.get_ingestion_status(
            organization_id=organization_id,
            document_id=document_id,
            access_token=credentials.credentials,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Knowledge document not found") from exc
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in {401, 403}:
            raise HTTPException(status_code=403, detail="Knowledge document permission denied") from exc
        raise HTTPException(status_code=502, detail="Knowledge status request failed") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="Knowledge status request failed") from exc


@router.post("/documents/{document_id}/queue", status_code=202)
async def requeue_knowledge_document(
    document_id: UUID,
    organization_id: Annotated[UUID, Query()],
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
    runtime: KnowledgeRuntime = Depends(get_knowledge_runtime),  # noqa: B008
) -> dict:
    if runtime.queue is None:
        raise HTTPException(status_code=503, detail="Knowledge ingestion queue is unavailable")
    try:
        job_id = await runtime.queue.enqueue(
            organization_id=organization_id,
            document_id=document_id,
            access_token=credentials.credentials,
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in {401, 403}:
            raise HTTPException(status_code=403, detail="Knowledge document permission denied") from exc
        if exc.response.status_code == 404:
            raise HTTPException(status_code=404, detail="Knowledge document not found") from exc
        raise HTTPException(status_code=502, detail="Knowledge requeue request failed") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="Knowledge requeue request failed") from exc
    return {
        "organization_id": str(organization_id),
        "document_id": str(document_id),
        "job_id": str(job_id),
        "status": "queued",
    }


@router.post("/search")
async def search_knowledge(
    body: KnowledgeSearchBody,
    credentials: HTTPAuthorizationCredentials = Depends(bearer),  # noqa: B008
    runtime: KnowledgeRuntime = Depends(get_knowledge_runtime),  # noqa: B008
) -> dict:
    try:
        result = await runtime.search.search(
            organization_id=body.organization_id,
            query=body.query,
            limit=body.limit,
            document_id=body.document_id,
            access_token=credentials.credentials,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid knowledge search request") from exc
    except (RuntimeError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=502, detail="Knowledge retrieval failed") from exc
    return {
        "hits": [
            {
                "chunk_id": str(hit.chunk_id),
                "document_id": str(hit.document_id),
                "content": hit.content,
                "metadata": hit.metadata,
                "score": hit.score,
            }
            for hit in result.hits
        ],
        "degraded_sources": list(result.degraded_sources),
    }
