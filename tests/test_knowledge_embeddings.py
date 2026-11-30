import httpx
import pytest

from dang.knowledge.embeddings import TextEmbeddingInferenceProvider
from dang.knowledge.runtime_factory import build_embedding_provider


@pytest.mark.asyncio
async def test_tei_embedding_adapter_validates_and_returns_1024_dimensions():
    async def handler(request):
        assert request.url.path == "/embed"
        assert request.headers["Authorization"] == "Bearer test-key"
        return httpx.Response(200, json=[[0.25] * 1024])

    provider = TextEmbeddingInferenceProvider(
        base_url="http://embeddings:80",
        api_key="test-key",
        allow_insecure_http=True,
        transport=httpx.MockTransport(handler),
    )

    vector = await provider.embed_query("company policy")

    assert len(vector) == 1024
    assert vector[0] == 0.25


@pytest.mark.asyncio
async def test_tei_embedding_adapter_rejects_wrong_dimensions():
    async def handler(request):
        return httpx.Response(200, json=[[0.1, 0.2]])

    provider = TextEmbeddingInferenceProvider(
        base_url="http://localhost:8080",
        dimensions=1024,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ValueError, match="Expected 1024"):
        await provider.embed_query("company policy")




def test_tei_embedding_adapter_rejects_internal_http_without_explicit_opt_in():
    with pytest.raises(ValueError, match="explicitly trusted internal HTTP"):
        TextEmbeddingInferenceProvider(base_url="http://embeddings:80")


def test_tei_embedding_adapter_rejects_insecure_remote_endpoint():
    with pytest.raises(ValueError, match="HTTPS or loopback"):
        TextEmbeddingInferenceProvider(base_url="http://embedding.internal")



def test_runtime_embedding_builder_requires_explicit_private_http_opt_in(monkeypatch):
    monkeypatch.delenv("DANG_EMBEDDING_ALLOW_INSECURE_HTTP", raising=False)
    with pytest.raises(ValueError, match="explicitly trusted internal HTTP"):
        build_embedding_provider(
            base_url="http://embeddings:80",
            dimensions=1024,
            batch_size=16,
        )

    monkeypatch.setenv("DANG_EMBEDDING_ALLOW_INSECURE_HTTP", "true")
    provider = build_embedding_provider(
        base_url="http://embeddings:80",
        dimensions=1024,
        batch_size=16,
    )
    assert provider._url == "http://embeddings:80/embed"


def test_runtime_embedding_builder_rejects_ambiguous_http_opt_in(monkeypatch):
    monkeypatch.setenv("DANG_EMBEDDING_ALLOW_INSECURE_HTTP", "yes")
    with pytest.raises(RuntimeError, match="must be true or false"):
        build_embedding_provider(
            base_url="http://embeddings:80",
            dimensions=1024,
            batch_size=16,
        )
