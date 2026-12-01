from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from hmac import compare_digest
from math import isfinite
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, Header, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from dang.core.config import Settings, get_settings

logger = logging.getLogger(__name__)
MIN_API_KEY_LENGTH = 32


class EmbeddingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    inputs: list[Annotated[str, Field(min_length=1, max_length=12000)]] = Field(
        min_length=1, max_length=32
    )

    @field_validator("inputs")
    @classmethod
    def reject_blank_inputs(cls, values: list[str]) -> list[str]:
        if any(not value.strip() for value in values):
            raise ValueError("Embedding inputs cannot be blank")
        return values


def _load_model(model_dir: str, device: str, *, use_fp16: bool) -> Any:
    path = Path(model_dir).expanduser()
    if not path.is_dir():
        raise RuntimeError(
            "DANG_MODEL_DIR must point to an existing local BGE-M3 model directory; "
            "the embedding service does not download model files at runtime"
        )
    try:
        from FlagEmbedding import BGEM3FlagModel
    except ImportError as exc:
        raise RuntimeError(
            'Install the optional dependency with: pip install -e ".[embedding]"'
        ) from exc

    use_fp16 = device.startswith("cuda") and use_fp16
    logger.info("Loading local BGE-M3 model", extra={"device": device})
    return BGEM3FlagModel(
        str(path.resolve()),
        use_fp16=use_fp16,
        devices=[device],
    )


def create_app(
    *,
    model: Any | None = None,
    api_key: str | None = None,
    model_dir: str | None = None,
    device: str | None = None,
    max_length: int | None = None,
    batch_size: int | None = None,
    settings: Settings | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configured_key = (
        api_key
        if api_key is not None
        else settings.dang_embedding_api_key.get_secret_value()
    )
    if (
        not configured_key
        or configured_key != configured_key.strip()
        or len(configured_key) < MIN_API_KEY_LENGTH
    ):
        raise RuntimeError(
            "DANG_EMBEDDING_API_KEY must be a non-whitespace secret of at least "
            f"{MIN_API_KEY_LENGTH} characters; refusing to start with a weak or unauthenticated key"
        )
    configured_model_dir = model_dir if model_dir is not None else settings.dang_model_dir
    configured_device = device if device is not None else settings.dang_embedding_device
    configured_max_length = (
        max_length if max_length is not None else settings.dang_embedding_max_length
    )
    configured_batch_size = (
        batch_size if batch_size is not None else settings.dang_embedding_server_batch_size
    )
    if not 1 <= configured_max_length <= 8192:
        raise ValueError("DANG_EMBEDDING_MAX_LENGTH must be between 1 and 8192")
    if not 1 <= configured_batch_size <= 32:
        raise ValueError("DANG_EMBEDDING_SERVER_BATCH_SIZE must be between 1 and 32")

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        application.state.model = model or _load_model(
            configured_model_dir, configured_device, use_fp16=settings.dang_embedding_use_fp16
        )
        yield
        application.state.model = None

    application = FastAPI(
        title="DANG Local Embedding Service",
        version="1.0.0",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    application.state.model = model

    @application.get("/health")
    def health() -> dict[str, object]:
        return {
            "status": "ok" if application.state.model is not None else "starting",
            "model_loaded": application.state.model is not None,
            "dimensions": 1024,
        }

    @application.post("/embed")
    def embed(
        payload: EmbeddingRequest,
        authorization: str | None = Header(default=None),
    ) -> list[list[float]]:
        expected = f"Bearer {configured_key}"
        if authorization is None or not compare_digest(authorization, expected):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid embedding service credentials",
            )
        active_model = application.state.model
        if active_model is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Embedding model is not ready",
            )
        try:
            result = active_model.encode(
                payload.inputs,
                batch_size=min(configured_batch_size, len(payload.inputs)),
                max_length=configured_max_length,
                return_dense=True,
                return_sparse=False,
                return_colbert_vecs=False,
            )
            dense = result["dense_vecs"]
            vectors = dense.tolist() if hasattr(dense, "tolist") else dense
            if not isinstance(vectors, list) or len(vectors) != len(payload.inputs):
                raise ValueError("Embedding model returned an invalid batch")
            normalized: list[list[float]] = []
            for vector in vectors:
                values = vector.tolist() if hasattr(vector, "tolist") else vector
                if not isinstance(values, list) or len(values) != 1024:
                    raise ValueError("Embedding model must return 1024-dimensional vectors")
                converted = [float(value) for value in values]
                if any(not isfinite(value) for value in converted):
                    raise ValueError("Embedding model returned a non-finite value")
                normalized.append(converted)
            return normalized
        except HTTPException:
            raise
        except Exception as exc:
            logger.exception("BGE-M3 inference failed")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Embedding inference failed",
            ) from exc

    return application


def main() -> None:
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        create_app(settings=settings),
        host=settings.dang_embedding_bind,
        port=settings.dang_embedding_port,
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()
