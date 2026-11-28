import json

import httpx
import pytest

from dang.knowledge.google import GoogleGeminiEmbeddingProvider, GoogleGeminiLanguageDetector


@pytest.mark.asyncio
async def test_google_embedding_provider_uses_retrieval_prompts_and_validates_vectors():
    requests = []

    async def handler(request):
        requests.append(request)
        payload = json.loads(request.content)
        assert request.url.path.endswith("/models/gemini-embedding-2:embedContent")
        assert request.headers["x-goog-api-key"] == "test-google-key"
        assert payload["output_dimensionality"] == 1024
        text = payload["content"]["parts"][0]["text"]
        assert text.startswith("title: none | text: ")
        return httpx.Response(200, json={"embedding": {"values": [0.125] * 1024}})

    provider = GoogleGeminiEmbeddingProvider(
        api_key="test-google-key",
        transport=httpx.MockTransport(handler),
    )
    vectors = await provider.embed_documents(["policy one", "policy two"])

    assert len(vectors) == 2
    assert all(len(vector) == 1024 for vector in vectors)
    assert len(requests) == 2

    async def query_handler(request):
        payload = json.loads(request.content)
        assert payload["content"]["parts"][0]["text"] == (
            "task: search result | query: find the policy"
        )
        return httpx.Response(200, json={"embedding": {"values": [0.25] * 1024}})

    query_provider = GoogleGeminiEmbeddingProvider(
        api_key="test-google-key",
        transport=httpx.MockTransport(query_handler),
    )
    query_vector = await query_provider.embed_query("find the policy")
    assert len(query_vector) == 1024
    assert query_vector[0] == 0.25


@pytest.mark.asyncio
async def test_google_embedding_provider_rejects_invalid_vector_dimensions():
    async def handler(request):
        return httpx.Response(200, json={"embedding": {"values": [0.1, 0.2]}})

    provider = GoogleGeminiEmbeddingProvider(
        api_key="test-google-key",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(ValueError, match="1024 finite numeric values"):
        await provider.embed_query("query")


@pytest.mark.asyncio
async def test_google_language_detector_is_open_vocabulary_and_metadata_only():
    seen = {}

    async def handler(request):
        seen["payload"] = json.loads(request.content)
        assert request.url.path.endswith("/models/gemini-3.1-flash-lite:generateContent")
        assert request.headers["x-goog-api-key"] == "test-google-key"
        return httpx.Response(
            200,
            json={
                "candidates": [{
                    "content": {
                        "parts": [{
                            "text": json.dumps({
                                "primary_language": "de",
                                "language_tags": ["de", "ja"],
                                "script_names": ["Latin", "Han", "Hiragana"],
                                "is_mixed": True,
                                "confidence": 0.94,
                            })
                        }]
                    }
                }]
            },
        )

    detector = GoogleGeminiLanguageDetector(
        api_key="test-google-key",
        max_input_chars=1000,
        transport=httpx.MockTransport(handler),
    )
    source = ("Betriebsanleitung. 在庫管理の手順。 " * 100)
    result = await detector.detect(source)

    prompt = seen["payload"]["contents"][0]["parts"][0]["text"]
    assert "no language allowlist" in prompt
    assert "Do not translate" in prompt
    assert result.primary_language == "de"
    assert result.language_tags == ("de", "ja")
    assert result.is_mixed is True
    assert result.confidence == 0.94
    assert result.sampled is True
    assert result.status == "detected"
    assert source.startswith("Betriebsanleitung")


@pytest.mark.asyncio
async def test_google_language_detector_marks_low_confidence_as_unknown():
    async def handler(request):
        return httpx.Response(
            200,
            json={
                "candidates": [{
                    "content": {
                        "parts": [{
                            "text": json.dumps({
                                "primary_language": "fr",
                                "language_tags": ["fr"],
                                "script_names": ["Latin"],
                                "is_mixed": False,
                                "confidence": 0.2,
                            })
                        }]
                    }
                }]
            },
        )

    detector = GoogleGeminiLanguageDetector(
        api_key="test-google-key",
        transport=httpx.MockTransport(handler),
    )
    result = await detector.detect("A short uncertain string.")
    assert result.primary_language == "und"
    assert result.language_tags == ("und",)
    assert result.status == "uncertain"
    assert result.confidence == 0.0


def test_google_adapters_reject_missing_api_key_and_unapproved_models():
    with pytest.raises(ValueError, match="API key"):
        GoogleGeminiEmbeddingProvider(api_key="")
    with pytest.raises(ValueError, match="approved Google"):
        GoogleGeminiEmbeddingProvider(api_key="test", model="third-party-model")
    with pytest.raises(ValueError, match="API key"):
        GoogleGeminiLanguageDetector(api_key="")



@pytest.mark.asyncio
async def test_google_language_detector_rejects_malformed_language_tags():
    async def handler(request):
        return httpx.Response(
            200,
            json={
                "candidates": [{
                    "content": {
                        "parts": [{
                            "text": json.dumps({
                                "primary_language": "en_US",
                                "language_tags": ["en_US"],
                                "script_names": ["Latin"],
                                "is_mixed": False,
                                "confidence": 0.9,
                            })
                        }]
                    }
                }]
            },
        )

    detector = GoogleGeminiLanguageDetector(
        api_key="test-google-key",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(ValueError, match="invalid language metadata"):
        await detector.detect("Example text")
