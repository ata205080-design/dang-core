from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from dang.core.config import Settings

from dang.knowledge.embedding_server import create_app

TEST_API_KEY = "test-embedding-service-key-32-bytes-minimum"


class FakeEmbeddingModel:
    def encode(self, inputs, **kwargs):
        assert kwargs["return_dense"] is True
        assert kwargs["return_sparse"] is False
        return {"dense_vecs": [[0.25] * 1024 for _ in inputs]}


def test_local_embedding_service_returns_bge_m3_dense_vectors() -> None:
    app = create_app(model=FakeEmbeddingModel(), api_key=TEST_API_KEY)
    with TestClient(app) as client:
        response = client.post(
            "/embed",
            json={"inputs": ["دانش سازمانی", "Enterprise knowledge base"]},
            headers={"Authorization": f"Bearer {TEST_API_KEY}"},
        )

    assert response.status_code == 200
    vectors = response.json()
    assert len(vectors) == 2
    assert all(len(vector) == 1024 for vector in vectors)
    assert vectors[0][0] == 0.25


def test_local_embedding_service_requires_configured_key() -> None:
    with pytest.raises(RuntimeError, match="DANG_EMBEDDING_API_KEY must be"):
        create_app(model=FakeEmbeddingModel(), api_key="")


@pytest.mark.parametrize("weak_key", ["short-key", " " * 40, " padded-secret-value-that-is-long-enough "])
def test_local_embedding_service_rejects_weak_or_malformed_keys(weak_key: str) -> None:
    with pytest.raises(RuntimeError, match="at least 32 characters"):
        create_app(model=FakeEmbeddingModel(), api_key=weak_key)


def test_local_embedding_service_rejects_missing_or_invalid_key() -> None:
    app = create_app(model=FakeEmbeddingModel(), api_key=TEST_API_KEY)
    with TestClient(app) as client:
        missing = client.post("/embed", json={"inputs": ["private text"]})
        invalid = client.post(
            "/embed",
            json={"inputs": ["private text"]},
            headers={"Authorization": "Bearer wrong-embedding-service-key"},
        )

    assert missing.status_code == 401
    assert invalid.status_code == 401


def test_local_embedding_service_rejects_blank_inputs() -> None:
    app = create_app(model=FakeEmbeddingModel(), api_key=TEST_API_KEY)
    with TestClient(app) as client:
        response = client.post(
            "/embed",
            json={"inputs": ["   "]},
            headers={"Authorization": f"Bearer {TEST_API_KEY}"},
        )

    assert response.status_code == 422


def test_local_embedding_service_uses_injected_settings_snapshot() -> None:
    settings = Settings(
        dang_embedding_api_key=SecretStr(TEST_API_KEY),
        dang_embedding_max_length=512,
        dang_embedding_server_batch_size=4,
    )
    app = create_app(model=FakeEmbeddingModel(), settings=settings)

    with TestClient(app) as client:
        response = client.post(
            "/embed",
            json={"inputs": ["snapshot config"]},
            headers={"Authorization": f"Bearer {TEST_API_KEY}"},
        )

    assert response.status_code == 200
