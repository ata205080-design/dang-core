from dang.providers.contracts import (
    ChatMessage,
    GenerationRequest,
    GenerationResponse,
    ProviderCapabilities,
)
from dang.providers.usage import capture_model_usage, record_generation_usage
from dang.providers.routing import ModelRouter, ModelRoutingPolicy


def make_request():
    return GenerationRequest(
        messages=(ChatMessage("user", "hello"),),
        task="planning",
        language="en",
    )


def make_capabilities(**overrides):
    values = {
        "provider_id": "test",
        "model_id": "test-model",
        "local": True,
        "supported_tasks": frozenset({"planning"}),
        "input_cost_microusd_per_1k_tokens": 1000,
        "output_cost_microusd_per_1k_tokens": 2000,
    }
    values.update(overrides)
    return ProviderCapabilities(**values)


def test_usage_collector_aggregates_tokens_and_estimated_cost_without_prompt_data():
    with capture_model_usage() as collector:
        record_generation_usage(
            make_request(),
            GenerationResponse(
                content="private response text",
                provider_id="test",
                model_id="test-model",
                input_tokens=1500,
                output_tokens=500,
            ),
            make_capabilities(),
        )
    summary = collector.summary()
    assert summary.model_calls == 1
    assert summary.input_tokens == 1500
    assert summary.output_tokens == 500
    assert summary.total_tokens == 2000
    assert summary.estimated_cost_microusd == 2500
    assert summary.unmetered_calls == 0
    assert summary.unpriced_calls == 0
    assert not hasattr(summary, "content")


def test_usage_collector_marks_missing_token_metadata_as_unmetered():
    with capture_model_usage() as collector:
        record_generation_usage(
            make_request(),
            GenerationResponse(
                content="response",
                provider_id="test",
                model_id="test-model",
            ),
            make_capabilities(),
        )
    summary = collector.summary()
    assert summary.model_calls == 1
    assert summary.unmetered_calls == 1
    assert summary.unpriced_calls == 1
    assert summary.total_tokens == 0


def test_usage_collector_marks_missing_price_rates_as_unpriced():
    with capture_model_usage() as collector:
        record_generation_usage(
            make_request(),
            GenerationResponse(
                content="response",
                provider_id="test",
                model_id="test-model",
                input_tokens=10,
                output_tokens=5,
            ),
            make_capabilities(
                input_cost_microusd_per_1k_tokens=None,
                output_cost_microusd_per_1k_tokens=None,
            ),
        )
    summary = collector.summary()
    assert summary.total_tokens == 15
    assert summary.unpriced_calls == 1
    assert summary.estimated_cost_microusd == 0


def test_usage_collector_is_context_local():
    with capture_model_usage() as first:
        with capture_model_usage() as second:
            record_generation_usage(
                make_request(),
                GenerationResponse(
                    content="response",
                    provider_id="test",
                    model_id="test-model",
                    input_tokens=1,
                    output_tokens=1,
                ),
                make_capabilities(),
            )
        assert second.summary().model_calls == 1
        assert first.summary().model_calls == 0


def test_model_router_records_successful_provider_usage():
    class FakeProvider:
        capabilities = make_capabilities()

        async def generate(self, request):
            return GenerationResponse(
                content="ok",
                provider_id="test",
                model_id="test-model",
                input_tokens=20,
                output_tokens=10,
            )

    import asyncio

    router = ModelRouter({"test": FakeProvider()})

    async def run():
        with capture_model_usage() as collector:
            response = await router.generate(
                request=make_request(),
                policy=ModelRoutingPolicy(preferred_provider_ids=("test",)),
            )
        return response, collector.summary()

    response, summary = asyncio.run(run())
    assert response.content == "ok"
    assert summary.model_calls == 1
    assert summary.total_tokens == 30
    assert summary.estimated_cost_microusd == 40
