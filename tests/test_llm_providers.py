from uuid import uuid4

import httpx
import pytest

from dang.providers.contracts import (
    ChatMessage,
    GenerationRequest,
    ProviderCapabilities,
    ProviderRejectedError,
    ProviderUnavailableError,
    ProviderUsageContext,
)
from dang.providers.gemini import GeminiProvider
from dang.providers.ollama import OllamaProvider
from dang.providers.openai_compatible import OpenAICompatibleProvider
from dang.providers.routing import ModelRouter, ModelRoutingPolicy


def request(**kwargs):
    defaults = {
        "messages": (
            ChatMessage("system", "You are DANG."),
            ChatMessage("user", "Summarize the policy."),
        ),
        "task": "summarization",
        "language": "en",
    }
    defaults.update(kwargs)
    return GenerationRequest(**defaults)


def capabilities(provider_id, model_id, *, local=False, tasks=frozenset({"*"}), json_schema=True):
    return ProviderCapabilities(
        provider_id=provider_id,
        model_id=model_id,
        local=local,
        supported_tasks=tasks,
        supported_languages=frozenset({"en", "fa", "ar"}),
        supports_json_schema=json_schema,
        max_output_tokens=8192,
    )


@pytest.mark.asyncio
async def test_openai_compatible_adapter_maps_messages_and_usage():
    observed = {}

    async def handler(request):
        observed["payload"] = request
        return httpx.Response(
            200,
            json={
                "choices": [{
                    "message": {"content": "Summary"},
                    "finish_reason": "stop",
                }],
                "usage": {"prompt_tokens": 11, "completion_tokens": 7},
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenAICompatibleProvider(
        base_url="https://api.example.com/v1",
        model="test-model",
        provider_id="openai",
        api_key="secret",
        capabilities=capabilities("openai", "test-model"),
        client=client,
    )
    result = await provider.generate(request())
    sent = observed["payload"]
    assert sent.url.path == "/v1/chat/completions"
    assert sent.headers["Authorization"] == "Bearer secret"
    assert result.content == "Summary"
    assert result.input_tokens == 11
    await client.aclose()


@pytest.mark.asyncio
async def test_gemini_adapter_maps_system_instruction_and_usage():
    async def handler(request):
        payload = __import__("json").loads(request.content)
        assert payload["systemInstruction"]["parts"][0]["text"] == "You are DANG."
        assert payload["contents"][0]["role"] == "user"
        assert request.headers["x-goog-api-key"] == "gemini-secret"
        return httpx.Response(
            200,
            json={
                "candidates": [{
                    "content": {"parts": [{"text": "پاسخ فارسی"}]},
                    "finishReason": "STOP",
                }],
                "usageMetadata": {
                    "promptTokenCount": 13,
                    "candidatesTokenCount": 5,
                    "totalTokenCount": 18,
                },
                "responseId": "gemini-response-123",
                "modelVersion": "gemini-test-v2",
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = GeminiProvider(
        model="gemini-test",
        api_key="gemini-secret",
        capabilities=capabilities("gemini", "gemini-test"),
        client=client,
    )
    result = await provider.generate(request(language="fa"))
    assert result.content == "پاسخ فارسی"
    assert result.input_tokens == 13
    assert result.output_tokens == 5
    assert result.usage_receipt is not None
    assert result.usage_receipt.status == "verified"
    assert result.usage_receipt.total_token_count == 18
    assert result.usage_receipt.provider_response_id == "gemini-response-123"
    assert result.usage_receipt.provider_model_version == "gemini-test-v2"
    await client.aclose()


@pytest.mark.parametrize(
    ("usage_metadata", "expected_status"),
    [
        (None, "missing"),
        ({"promptTokenCount": 3}, "incomplete"),
        (
            {"promptTokenCount": 3, "candidatesTokenCount": 2, "totalTokenCount": 4},
            "invalid",
        ),
        (
            {"promptTokenCount": 3, "candidatesTokenCount": 2, "totalTokenCount": 5},
            "verified",
        ),
        (
            {"promptTokenCount": 3, "candidatesTokenCount": True, "totalTokenCount": 5},
            "invalid",
        ),
    ],
)
@pytest.mark.asyncio
async def test_gemini_usage_receipt_fails_closed_for_missing_or_invalid_metadata(
    usage_metadata, expected_status
):
    async def handler(request):
        body = {
            "candidates": [{
                "content": {"parts": [{"text": "Answer"}]},
                "finishReason": "STOP",
            }],
            "responseId": "receipt-test-response",
            "modelVersion": "gemini-test-v1",
        }
        if usage_metadata is not None:
            body["usageMetadata"] = usage_metadata
        return httpx.Response(200, json=body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = GeminiProvider(
        model="gemini-test",
        api_key="gemini-secret",
        capabilities=capabilities("gemini", "gemini-test"),
        client=client,
    )
    result = await provider.generate(request())
    assert result.content == "Answer"
    assert result.usage_receipt is not None
    assert result.usage_receipt.status == expected_status
    await client.aclose()


@pytest.mark.asyncio
async def test_router_binds_gemini_usage_receipt_to_internal_call_context_only():
    context = ProviderUsageContext(
        organization_id=uuid4(),
        user_id=uuid4(),
        request_id=uuid4(),
        call_id=uuid4(),
        call_purpose="planning",
    )
    observed = {}

    async def handler(http_request):
        body = __import__("json").loads(http_request.content)
        observed["body"] = body
        serialized = http_request.content.decode("utf-8")
        for identity in (
            str(context.organization_id),
            str(context.user_id),
            str(context.request_id),
            str(context.call_id),
        ):
            assert identity not in serialized
        return httpx.Response(
            200,
            json={
                "candidates": [{
                    "content": {"parts": [{"text": __import__("json").dumps({"goal": "ok"})}]},
                    "finishReason": "STOP",
                }],
                "usageMetadata": {
                    "promptTokenCount": 8,
                    "candidatesTokenCount": 3,
                    "totalTokenCount": 11,
                },
                "responseId": "bound-response-1",
                "modelVersion": "gemini-bound-v1",
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = GeminiProvider(
        model="gemini-test",
        api_key="gemini-secret",
        capabilities=capabilities("gemini", "gemini-test"),
        client=client,
    )
    router = ModelRouter({"gemini": provider})
    result = await router.generate(
        request=request(usage_context=context),
        policy=ModelRoutingPolicy(
            preferred_provider_ids=("gemini",),
            allow_fallback=False,
        ),
    )

    assert result.usage_event is not None
    assert result.usage_event.context == context
    assert result.usage_event.receipt.status == "verified"
    assert result.usage_event.provider_response_id == "bound-response-1"
    assert result.usage_event.provider_model_version == "gemini-bound-v1"
    assert result.usage_event.observed_at.tzinfo is not None
    assert "systemInstruction" in observed["body"]
    await client.aclose()


@pytest.mark.asyncio
async def test_ollama_adapter_uses_local_chat_contract():
    async def handler(request):
        payload = __import__("json").loads(request.content)
        assert payload["stream"] is False
        assert payload["options"]["num_predict"] == 2048
        return httpx.Response(
            200,
            json={
                "message": {"content": "Local answer"},
                "prompt_eval_count": 9,
                "eval_count": 4,
                "done": True,
            },
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OllamaProvider(
        base_url="http://localhost:11434",
        model="qwen-test",
        capabilities=capabilities("ollama", "qwen-test", local=True),
        client=client,
    )
    result = await provider.generate(request(data_classification="restricted"))
    assert result.content == "Local answer"
    assert result.finish_reason == "stop"
    await client.aclose()


@pytest.mark.asyncio
async def test_router_enforces_restricted_data_local_only_and_preferences():
    cloud = OpenAICompatibleProvider(
        base_url="https://api.example.com/v1",
        model="cloud",
        provider_id="openai",
        api_key=None,
        capabilities=capabilities("openai", "cloud"),
    )
    local = OllamaProvider(
        base_url="http://localhost:11434",
        model="local",
        capabilities=capabilities("ollama", "local", local=True),
    )
    router = ModelRouter({"openai": cloud, "ollama": local})
    eligible = router.eligible_provider_ids(
        request=request(data_classification="restricted"),
        policy=ModelRoutingPolicy(preferred_provider_ids=("openai", "ollama")),
    )
    assert eligible == ("ollama",)


@pytest.mark.asyncio
async def test_router_falls_back_only_for_temporary_provider_failure():
    class FailingProvider:
        def __init__(self, provider_id, error):
            self._capabilities = capabilities(provider_id, provider_id)
            self.error = error
            self.calls = 0

        @property
        def capabilities(self):
            return self._capabilities

        async def generate(self, generation_request):
            self.calls += 1
            if self.error:
                raise self.error
            from dang.providers.contracts import GenerationResponse
            return GenerationResponse(
                "ok", self._capabilities.provider_id, self._capabilities.model_id
            )

    first = FailingProvider("first", ProviderUnavailableError("down"))
    second = FailingProvider("second", None)
    router = ModelRouter({"first": first, "second": second})
    result = await router.generate(
        request=request(),
        policy=ModelRoutingPolicy(preferred_provider_ids=("first", "second")),
    )
    assert result.provider_id == "second"
    assert first.calls == second.calls == 1

    rejected = FailingProvider("rejected", ProviderRejectedError("unauthorized"))
    fallback = FailingProvider("fallback", None)
    router = ModelRouter({"rejected": rejected, "fallback": fallback})
    with pytest.raises(ProviderRejectedError):
        await router.generate(
            request=request(),
            policy=ModelRoutingPolicy(preferred_provider_ids=("rejected", "fallback")),
        )
    assert fallback.calls == 0


def test_router_filters_languages_and_json_schema_capabilities():
    provider = OpenAICompatibleProvider(
        base_url="https://api.example.com/v1",
        model="limited",
        provider_id="limited",
        api_key=None,
        capabilities=ProviderCapabilities(
            provider_id="limited",
            model_id="limited",
            local=False,
            supported_tasks=frozenset({"chat"}),
            supported_languages=frozenset({"en"}),
            supports_json_schema=False,
        ),
    )
    router = ModelRouter({"limited": provider})
    assert router.eligible_provider_ids(
        request=request(task="summarization"),
        policy=ModelRoutingPolicy(),
    ) == ()
    assert router.eligible_provider_ids(
        request=request(
            task="chat",
            language="fa",
            response_schema={"type": "object"},
        ),
        policy=ModelRoutingPolicy(),
    ) == ()


def test_provider_adapters_reject_unsafe_remote_http_and_url_userinfo():
    for base_url in ("http://api.example.com/v1", "http://localhost.evil/v1", "https://user:pass@example.com"):
        with pytest.raises(ValueError, match="URL"):
            OpenAICompatibleProvider(
                base_url=base_url,
                model="model",
                provider_id="openai",
                api_key=None,
                capabilities=capabilities("openai", "model"),
            )
