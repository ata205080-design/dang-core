from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timezone

from dang.providers.contracts import (
    GenerationRequest,
    GenerationResponse,
    LLMProvider,
    ProviderUsageEvent,
    ProviderUnavailableError,
    language_base_code,
)


@dataclass(frozen=True)
class ModelRoutingPolicy:
    preferred_provider_ids: tuple[str, ...] = ()
    allowed_provider_ids: frozenset[str] | None = None
    allow_cloud: bool = True
    require_local: bool = False
    allow_fallback: bool = True

    def __post_init__(self) -> None:
        if self.require_local and self.allow_cloud:
            object.__setattr__(self, "allow_cloud", False)


class ModelRouter:
    """Selects providers by tenant policy, privacy classification and capabilities."""

    def __init__(self, providers: Mapping[str, LLMProvider]) -> None:
        if not providers:
            raise ValueError("At least one LLM provider must be registered")
        for provider_id, provider in providers.items():
            if provider_id != provider.capabilities.provider_id:
                raise ValueError("Provider registry key does not match provider identity")
        self._providers = dict(providers)

    def eligible_provider_ids(
        self,
        *,
        request: GenerationRequest,
        policy: ModelRoutingPolicy,
    ) -> tuple[str, ...]:
        local_only = (
            policy.require_local
            or not policy.allow_cloud
            or request.data_classification == "restricted"
        )
        allowed = policy.allowed_provider_ids
        language = language_base_code(request.language)
        eligible = []
        for provider_id, provider in self._providers.items():
            capabilities = provider.capabilities
            if allowed is not None and provider_id not in allowed:
                continue
            if local_only and not capabilities.local:
                continue
            if request.task not in capabilities.supported_tasks and "*" not in capabilities.supported_tasks:
                continue
            if (
                capabilities.supported_languages
                and "*" not in capabilities.supported_languages
                and language not in capabilities.supported_languages
            ):
                continue
            if request.response_schema is not None and not capabilities.supports_json_schema:
                continue
            if request.max_output_tokens > capabilities.max_output_tokens:
                continue
            eligible.append(provider_id)

        preference_rank = {
            provider_id: index for index, provider_id in enumerate(policy.preferred_provider_ids)
        }
        eligible.sort(
            key=lambda provider_id: (
                preference_rank.get(provider_id, len(preference_rank)),
                self._providers[provider_id].capabilities.cost_rank,
                self._providers[provider_id].capabilities.latency_rank,
                provider_id,
            )
        )
        return tuple(eligible)

    async def generate(
        self,
        *,
        request: GenerationRequest,
        policy: ModelRoutingPolicy,
    ) -> GenerationResponse:
        candidates = self.eligible_provider_ids(request=request, policy=policy)
        if not candidates:
            raise RuntimeError("No LLM provider satisfies the organization routing policy")
        last_error: ProviderUnavailableError | None = None
        for index, provider_id in enumerate(candidates):
            try:
                response = await self._providers[provider_id].generate(request)
                # Provider adapters cannot supply or override trusted tenant identity.
                response = replace(response, usage_event=None)
                if request.usage_context is None or response.usage_receipt is None:
                    return response
                event = ProviderUsageEvent(
                    context=request.usage_context,
                    provider_id=response.provider_id,
                    model_id=response.model_id,
                    provider_model_version=response.usage_receipt.provider_model_version,
                    provider_response_id=response.usage_receipt.provider_response_id,
                    receipt=response.usage_receipt,
                    observed_at=datetime.now(timezone.utc),
                )
                return replace(response, usage_event=event)
            except ProviderUnavailableError as exc:
                last_error = exc
                if not policy.allow_fallback or index == len(candidates) - 1:
                    raise
        if last_error is not None:
            raise last_error
        raise RuntimeError("LLM routing completed without a provider response")
