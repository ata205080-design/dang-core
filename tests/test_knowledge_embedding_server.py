from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from dang.knowledge.embedding_server import create_app


class FakeEmbeddingModel:
    def encode(self, inputs, **kwargs):
        assert kwargs["return_dense"] is True
        assert kwargs["return_sparse"] is False
        return {"dense_vecs": [[0.25] * 1024 for _ in inputs]}


def test_local_embedding_service_returns_bge_m3_dense_vectors() -> None:
    app = create_app(model=FakeEmbeddingModel(), api_key="test-key")
    with TestClient(app) as client:
        response = client.post(
            "/embed",
            json={"inputs": ["دانش سازمانی", "Enterprise knowledge base"]},
            headers={"Authorization": "Bearer test-key"},
        )

    assert response.status_code == 200
    vectors = response.json()
    assert len(vectors) == 2
    assert all(len(vector) == 1024 for vector in vectors)
    assert vectors[0][0] == 0.25


def test_local_embedding_service_requires_configured_key() -> None:
    with pytest.raises(RuntimeError, match="DANG_EMBEDDING_API_KEY must be configured"):
        create_app(model=FakeEmbeddingModel(), api_key="")


def test_local_embedding_service_rejects_missing_or_invalid_key() -> None:
    app = create_app(model=FakeEmbeddingModel(), api_key="test-key")
    with TestClient(app) as client:
        missing = client.post("/embed", json={"inputs": ["private text"]})
        invalid = client.post(
            "/embed",
            json={"inputs": ["private text"]},
            headers={"Authorization": "Bearer wrong-key"},
        )

    assert missing.status_code == 401
    assert invalid.status_code == 401


def test_local_embedding_service_rejects_blank_inputs() -> None:
    app = create_app(model=FakeEmbeddingModel(), api_key="test-key")
    with TestClient(app) as client:
        response = client.post(
            "/embed",
            json={"inputs": ["   "]},
            headers={"Authorization": "Bearer test-key"},
        )

    assert response.status_code == 422
