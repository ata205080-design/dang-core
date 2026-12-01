from __future__ import annotations

import json
import re
from collections.abc import Mapping
from uuid import UUID

import httpx

from dang.core.agent import AgentCore
from dang.core.config import Settings, get_settings
from dang.core.harness import HarnessPolicy
from dang.core.responder import LLMFinalResponseGenerator
from dang.guardrails.engine import GuardrailEngine
from dang.integrations.supabase_identity import SupabaseIdentityProvider
from dang.integrations.supabase_rest import SupabaseRestClient
from dang.knowledge.runtime import KnowledgeRuntime
from dang.planner.planner import Planner
from dang.providers.contracts import ProviderCapabilities
from dang.providers.gemini import GeminiProvider
from dang.providers.ollama import OllamaProvider
from dang.providers.openai_compatible import OpenAICompatibleProvider
from dang.providers.routing import ModelRouter, ModelRoutingPolicy
from dang.tools.adapters.api import ApiFunctionExecutor, ApiTarget
from dang.tools.adapters.local import LocalFunctionExecutor, LocalTool
from dang.tools.adapters.mcp import McpFunctionExecutor, McpTarget
from dang.tools.adapters.routing import ProviderRoutingExecutor
from dang.tools.egress_policy import require_egress_policy_acknowledgement
from dang.tools.approvals import ApprovalStore
from dang.tools.dispatcher import ToolDispatcher, ToolExecutor
from dang.tools.idempotency import InMemoryIdempotencyStore
from dang.tools.operation_handler import SupabaseToolOperationHandler
from dang.tools.operation_ledger import SupabaseOperationLedger
from dang.tools.operation_worker import OperationOutboxWorker
from dang.tools.registry import ToolRegistry
from dang.tools.supabase_execution_persistence import SupabaseExecutionPersistence
from dang.tools.supabase_registry import SupabaseToolRegistry


class _UnavailableApprovalStore(ApprovalStore):
    """Fallback-only store; production approvals are loaded from Supabase persistence."""

    async def get_valid(self, approval_id):
        return None



def build_harness_policy_from_environment(
    settings: Settings | None = None,
) -> HarnessPolicy:
    """Build bounded Agent execution limits from one validated settings snapshot."""
    try:
        settings = settings or get_settings()
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    return HarnessPolicy(
        max_wall_time_seconds=settings.dang_harness_max_wall_time_seconds,
        max_steps=settings.dang_harness_max_steps,
        max_tool_calls=settings.dang_harness_max_tool_calls,
        max_model_calls=settings.dang_harness_max_model_calls,
        max_total_tokens=settings.dang_harness_max_total_tokens,
        max_estimated_cost_microusd=settings.dang_harness_max_cost_microusd,
        require_usage_metadata=settings.dang_harness_require_usage_metadata,
        require_cost_metadata=settings.dang_harness_require_cost_metadata,
    )


def _optional_cost_value(name: str, raw: str) -> int | None:
    if not raw.strip():
        return None
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a non-negative integer") from exc
    if not 0 <= value <= 1_000_000_000_000:
        raise RuntimeError(f"{name} must be between 0 and 1000000000000")
    return value


def build_api_targets_from_environment(
    settings: Settings | None = None,
) -> dict[tuple[UUID, str], ApiTarget]:
    """Load fixed API destinations; secrets are referenced only by server env name."""
    settings = settings or get_settings()
    raw = settings.dang_api_targets_json.strip()
    if not raw:
        return {}
    if len(raw) > 65536:
        raise RuntimeError("DANG_API_TARGETS_JSON exceeds the 64 KiB limit")

    def reject_duplicate_keys(pairs):
        values = {}
        for key, value in pairs:
            if key in values:
                raise ValueError("Duplicate API target configuration key")
            values[key] = value
        return values

    try:
        definitions = json.loads(raw, object_pairs_hook=reject_duplicate_keys)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            "DANG_API_TARGETS_JSON must be valid JSON without duplicate keys"
        ) from exc
    if not isinstance(definitions, list) or not 1 <= len(definitions) <= 100:
        raise RuntimeError("DANG_API_TARGETS_JSON must contain 1 to 100 target objects")

    expected = {
        "organization_id",
        "target_ref",
        "url",
        "allowed_hostname",
        "auth_header_name",
        "secret_env",
        "timeout_seconds",
        "max_request_bytes",
        "max_response_bytes",
    }
    targets: dict[tuple[UUID, str], ApiTarget] = {}
    for item in definitions:
        required = {
            "organization_id",
            "target_ref",
            "url",
            "allowed_hostname",
            "auth_header_name",
            "secret_env",
        }
        if not isinstance(item, dict) or set(item) - expected or not required.issubset(item):
            raise RuntimeError("API target definition has missing or unknown fields")
        try:
            organization_id = UUID(item["organization_id"])
        except (TypeError, ValueError) as exc:
            raise RuntimeError("API target organization_id must be a UUID") from exc

        target_ref = item["target_ref"]
        secret_env = item["secret_env"]
        if (
            not isinstance(target_ref, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", target_ref)
            or not isinstance(secret_env, str)
            or not re.fullmatch(r"DANG_API_SECRET_[A-Z0-9_]{1,48}", secret_env)
        ):
            raise RuntimeError("API target reference or secret environment name is invalid")
        target_key = (organization_id, target_ref)
        if target_key in targets:
            raise RuntimeError("API target reference is duplicated within an organization")

        secret = settings.get_dynamic_secret(secret_env)
        if len(secret) < 16:
            raise RuntimeError(
                f"API target secret {secret_env} must contain at least 16 characters"
            )
        try:
            targets[target_key] = ApiTarget(
                organization_id=organization_id,
                url=item["url"],
                allowed_hostname=item["allowed_hostname"],
                auth_header_name=item["auth_header_name"],
                auth_secret=secret,
                timeout_seconds=item.get("timeout_seconds", 20),
                max_request_bytes=item.get("max_request_bytes", 1_048_576),
                max_response_bytes=item.get("max_response_bytes", 1_048_576),
            )
        except (TypeError, ValueError) as exc:
            raise RuntimeError(f"API target {target_ref} is invalid") from exc
    return targets


def build_mcp_targets_from_environment(
    settings: Settings | None = None,
) -> dict[tuple[UUID, str], McpTarget]:
    """Load fixed MCP endpoints and explicit DANG-tool-to-server-tool bindings."""
    settings = settings or get_settings()
    raw = settings.dang_mcp_targets_json.strip()
    if not raw:
        return {}
    if len(raw) > 65536:
        raise RuntimeError("DANG_MCP_TARGETS_JSON exceeds the 64 KiB limit")

    def reject_duplicate_keys(pairs):
        values = {}
        for key, value in pairs:
            if key in values:
                raise ValueError("Duplicate MCP target configuration key")
            values[key] = value
        return values

    try:
        definitions = json.loads(raw, object_pairs_hook=reject_duplicate_keys)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            "DANG_MCP_TARGETS_JSON must be valid JSON without duplicate keys"
        ) from exc
    if not isinstance(definitions, list) or not 1 <= len(definitions) <= 100:
        raise RuntimeError("DANG_MCP_TARGETS_JSON must contain 1 to 100 target objects")

    expected = {
        "organization_id",
        "target_ref",
        "url",
        "allowed_hostname",
        "auth_header_name",
        "secret_env",
        "tool_bindings",
        "timeout_seconds",
        "max_request_bytes",
        "max_response_bytes",
    }
    required = {
        "organization_id",
        "target_ref",
        "url",
        "allowed_hostname",
        "auth_header_name",
        "secret_env",
        "tool_bindings",
    }
    targets: dict[tuple[UUID, str], McpTarget] = {}
    for item in definitions:
        if not isinstance(item, dict) or set(item) - expected or not required.issubset(item):
            raise RuntimeError("MCP target definition has missing or unknown fields")
        try:
            organization_id = UUID(item["organization_id"])
        except (TypeError, ValueError) as exc:
            raise RuntimeError("MCP target organization_id must be a UUID") from exc

        target_ref = item["target_ref"]
        secret_env = item["secret_env"]
        tool_bindings = item["tool_bindings"]
        if (
            not isinstance(target_ref, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", target_ref)
            or not isinstance(secret_env, str)
            or not re.fullmatch(r"DANG_MCP_SECRET_[A-Z0-9_]{1,48}", secret_env)
            or not isinstance(tool_bindings, dict)
        ):
            raise RuntimeError("MCP target reference, secret reference, or bindings are invalid")
        target_key = (organization_id, target_ref)
        if target_key in targets:
            raise RuntimeError("MCP target reference is duplicated within an organization")

        secret = settings.get_dynamic_secret(secret_env)
        if len(secret) < 16:
            raise RuntimeError(
                f"MCP target secret {secret_env} must contain at least 16 characters"
            )
        try:
            targets[target_key] = McpTarget(
                organization_id=organization_id,
                url=item["url"],
                allowed_hostname=item["allowed_hostname"],
                auth_header_name=item["auth_header_name"],
                auth_secret=secret,
                tool_bindings=tool_bindings,
                timeout_seconds=item.get("timeout_seconds", 20),
                max_request_bytes=item.get("max_request_bytes", 1_048_576),
                max_response_bytes=item.get("max_response_bytes", 1_048_576),
            )
        except (TypeError, ValueError) as exc:
            raise RuntimeError(f"MCP target {target_ref} is invalid") from exc
    return targets


def model_supports_text_generation(model: dict) -> bool:
    """Return whether a catalog entry is a user-facing text-generation model."""
    methods = model.get("supportedGenerationMethods")
    if not isinstance(methods, list) or "generateContent" not in methods:
        return False
    name = model.get("name")
    display_name = model.get("displayName")
    description = model.get("description")
    identity = " ".join(
        value.lower()
        for value in (name, display_name, description)
        if isinstance(value, str)
    )
    # These endpoints are not general conversational text-generation models.
    excluded_markers = ("-embedding", "embedding", "-tts", "text-to-speech", "-live")
    return not any(marker in identity for marker in excluded_markers)


def _discover_gemini_generate_models(
    *,
    api_key: str,
    allow_preview: bool,
) -> list[str]:
    """Discover all API-key-visible Gemini models that advertise generateContent."""
    url = "https://generativelanguage.googleapis.com/v1beta/models"
    model_pattern = re.compile(r"models/(gemini-[A-Za-z0-9][A-Za-z0-9._-]{0,127})")
    retired_markers = ("retired", "deprecated", "discontinued", "end_of_life")
    preview_markers = ("preview", "experimental", "-exp", "_exp")
    discovered: list[str] = []
    page_token: str | None = None

    try:
        with httpx.Client(timeout=15.0, follow_redirects=False) as client:
            for _ in range(20):
                params: dict[str, str | int] = {"pageSize": 100}
                if page_token:
                    params["pageToken"] = page_token
                response = client.get(
                    url,
                    params=params,
                    headers={"x-goog-api-key": api_key},
                )
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict):
                    raise RuntimeError("Gemini model catalog returned an invalid response")
                models = payload.get("models", [])
                if not isinstance(models, list):
                    raise RuntimeError("Gemini model catalog returned an invalid model list")
                for model in models:
                    if not isinstance(model, dict):
                        continue
                    name = model.get("name")
                    if not isinstance(name, str):
                        continue
                    match = model_pattern.fullmatch(name)
                    if match is None:
                        continue
                    if not model_supports_text_generation(model):
                        continue
                    lifecycle = str(
                        model.get("lifecycleStatus") or model.get("launchStage") or ""
                    ).lower()
                    description = " ".join(
                        str(model.get(field, ""))
                        for field in ("name", "displayName", "description")
                    ).lower()
                    if any(
                        marker in lifecycle or marker in description
                        for marker in retired_markers
                    ):
                        continue
                    if not allow_preview and any(
                        marker in lifecycle or marker in description
                        for marker in preview_markers
                    ):
                        continue
                    discovered.append(match.group(1))
                page_token = payload.get("nextPageToken")
                if not isinstance(page_token, str) or not page_token:
                    break
            if page_token:
                raise RuntimeError(
                    "Gemini model catalog exceeded the 2000-model pagination safety limit"
                )
    except httpx.HTTPError as exc:
        raise RuntimeError("Gemini model discovery is temporarily unavailable") from exc

    unique_models = list(dict.fromkeys(discovered))
    if not unique_models:
        raise RuntimeError(
            "No Gemini models with generateContent are available to the configured API key"
        )
    return unique_models


def build_model_router_from_environment(
    settings: Settings | None = None,
) -> tuple[ModelRouter, ModelRoutingPolicy]:
    try:
        settings = settings or get_settings()
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    languages = frozenset(
        value.strip().lower()
        for value in settings.dang_llm_languages.split(",")
        if value.strip()
    )
    if not languages:
        raise RuntimeError("DANG_LLM_LANGUAGES must list the enabled language codes")
    tasks = frozenset({"planning", "response", "summarization"})
    max_output_tokens = settings.dang_llm_max_output_tokens

    providers = {}
    gemini_key = (
        settings.dang_llm_gemini_api_key.get_secret_value().strip()
        or settings.gemini_api_key.get_secret_value().strip()
    )
    gemini_models_raw = settings.dang_llm_gemini_models.strip()
    legacy_gemini_model = settings.dang_llm_gemini_model.strip()
    gemini_models = (
        [value.strip() for value in gemini_models_raw.split(",") if value.strip()]
        if gemini_models_raw
        else ([legacy_gemini_model] if legacy_gemini_model else [])
    )
    allow_preview_models = settings.dang_llm_gemini_preview_models_enabled
    if len(gemini_models) == 1 and gemini_models[0].lower() in {"all", "*"}:
        if not gemini_key:
            raise RuntimeError("DANG_LLM_GEMINI_API_KEY is required for dynamic Gemini discovery")
        gemini_models = _discover_gemini_generate_models(
            api_key=gemini_key,
            allow_preview=allow_preview_models,
        )
    elif any(value.lower() in {"all", "*"} for value in gemini_models):
        raise RuntimeError("The Gemini all-model selector cannot be combined with explicit model IDs")
    if gemini_key or gemini_models:
        if not gemini_key or not gemini_models:
            raise RuntimeError(
                "DANG_LLM_GEMINI_API_KEY and at least one DANG_LLM_GEMINI_MODELS entry are required"
            )
        if len(gemini_models) > 100 or len(set(gemini_models)) != len(gemini_models):
            raise RuntimeError("DANG_LLM_GEMINI_MODELS must contain 1 to 100 unique model IDs")
        model_id_pattern = r"gemini-[A-Za-z0-9][A-Za-z0-9._-]{0,127}"
        if any(not re.fullmatch(model_id_pattern, model) for model in gemini_models):
            raise RuntimeError("DANG_LLM_GEMINI_MODELS contains an invalid Gemini model ID")
        for model in gemini_models:
            provider_id = "gemini" if len(gemini_models) == 1 else f"gemini:{model}"
            capabilities = ProviderCapabilities(
                provider_id=provider_id,
                model_id=model,
                local=False,
                supported_tasks=tasks,
                supported_languages=languages,
                supports_json_schema=True,
                max_output_tokens=max_output_tokens,
                cost_rank=1,
                latency_rank=2,
                input_cost_microusd_per_1k_tokens=_optional_cost_value(
                    "DANG_LLM_GEMINI_INPUT_COST_MICROUSD_PER_1K",
                    settings.dang_llm_gemini_input_cost_microusd_per_1k,
                ),
                output_cost_microusd_per_1k_tokens=_optional_cost_value(
                    "DANG_LLM_GEMINI_OUTPUT_COST_MICROUSD_PER_1K",
                    settings.dang_llm_gemini_output_cost_microusd_per_1k,
                ),
            )
            providers[provider_id] = GeminiProvider(
                model=model,
                api_key=gemini_key,
                capabilities=capabilities,
                allow_preview_models=allow_preview_models,
            )

    openai_base = settings.dang_llm_openai_base_url.strip()
    openai_model = settings.dang_llm_openai_model.strip()
    openai_key = settings.dang_llm_openai_api_key.get_secret_value().strip() or None
    if openai_base or openai_model or openai_key:
        if not openai_base or not openai_model:
            raise RuntimeError("DANG_LLM_OPENAI_BASE_URL and DANG_LLM_OPENAI_MODEL are required")
        capabilities = ProviderCapabilities(
            provider_id="openai",
            model_id=openai_model,
            local=False,
            supported_tasks=tasks,
            supported_languages=languages,
            supports_json_schema=True,
            max_output_tokens=max_output_tokens,
            cost_rank=3,
            latency_rank=2,
            input_cost_microusd_per_1k_tokens=_optional_cost_value(
                "DANG_LLM_OPENAI_INPUT_COST_MICROUSD_PER_1K",
                settings.dang_llm_openai_input_cost_microusd_per_1k,
            ),
            output_cost_microusd_per_1k_tokens=_optional_cost_value(
                "DANG_LLM_OPENAI_OUTPUT_COST_MICROUSD_PER_1K",
                settings.dang_llm_openai_output_cost_microusd_per_1k,
            ),
        )
        providers["openai"] = OpenAICompatibleProvider(
            base_url=openai_base,
            model=openai_model,
            provider_id="openai",
            api_key=openai_key,
            capabilities=capabilities,
        )

    ollama_base = settings.dang_llm_ollama_base_url.strip()
    ollama_model = settings.dang_llm_ollama_model.strip()
    if ollama_base or ollama_model:
        if not ollama_base or not ollama_model:
            raise RuntimeError("DANG_LLM_OLLAMA_BASE_URL and DANG_LLM_OLLAMA_MODEL are required")
        capabilities = ProviderCapabilities(
            provider_id="ollama",
            model_id=ollama_model,
            local=True,
            supported_tasks=tasks,
            supported_languages=languages,
            supports_json_schema=True,
            max_output_tokens=max_output_tokens,
            cost_rank=2,
            latency_rank=4,
            input_cost_microusd_per_1k_tokens=_optional_cost_value(
                "DANG_LLM_OLLAMA_INPUT_COST_MICROUSD_PER_1K",
                settings.dang_llm_ollama_input_cost_microusd_per_1k,
            ),
            output_cost_microusd_per_1k_tokens=_optional_cost_value(
                "DANG_LLM_OLLAMA_OUTPUT_COST_MICROUSD_PER_1K",
                settings.dang_llm_ollama_output_cost_microusd_per_1k,
            ),
        )
        providers["ollama"] = OllamaProvider(
            base_url=ollama_base,
            model=ollama_model,
            capabilities=capabilities,
        )

    if not providers:
        raise RuntimeError("At least one DANG LLM provider must be configured")

    require_local = settings.dang_llm_require_local
    allow_cloud = settings.dang_llm_allow_cloud
    if (require_local or not allow_cloud) and not any(
        provider.capabilities.local for provider in providers.values()
    ):
        raise RuntimeError("Local-only model policy requires a configured local provider")

    preferred_raw = [
        value.strip()
        for value in settings.dang_llm_preferred_providers.split(",")
        if value.strip()
    ]
    gemini_provider_ids = [
        provider_id for provider_id in providers if provider_id.startswith("gemini")
    ]
    preferred: list[str] = []
    for provider_id in preferred_raw:
        preferred.extend(gemini_provider_ids if provider_id == "gemini" else [provider_id])
    allowed_raw = settings.dang_llm_allowed_providers.strip()
    if allowed_raw:
        allowed_values = [
            value.strip() for value in allowed_raw.split(",") if value.strip()
        ]
        allowed_set = set()
        for provider_id in allowed_values:
            allowed_set.update(
                gemini_provider_ids if provider_id == "gemini" else {provider_id}
            )
        allowed = frozenset(allowed_set)
    else:
        allowed = None
    if allowed is not None and not allowed.issubset(providers):
        raise RuntimeError("DANG_LLM_ALLOWED_PROVIDERS contains an unconfigured provider")

    router = ModelRouter(providers)
    policy = ModelRoutingPolicy(
        preferred_provider_ids=preferred,
        allowed_provider_ids=allowed,
        allow_cloud=allow_cloud,
        require_local=require_local,
    )
    return router, policy


def build_agent_core_runtime(
    *,
    supabase_client: SupabaseRestClient,
    knowledge_runtime: KnowledgeRuntime,
    tool_registry: ToolRegistry | None = None,
    tool_executor: ToolExecutor | None = None,
    local_tools: Mapping[str, LocalTool] | None = None,
    settings: Settings | None = None,
) -> AgentCore:
    """Build Agent Core with a Supabase registry and optional provider adapters.

    Injected registries must enforce organization scoping and return only trusted,
    policy-complete tool definitions. Local functions are explicit server-side
    allowlists and can be added only to the default Supabase registry runtime.
    """
    try:
        settings = settings or get_settings()
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    if (tool_registry is None) != (tool_executor is None):
        raise ValueError("Custom tool registry and executor must be injected together")
    if local_tools is not None and tool_registry is not None:
        raise ValueError(
            "Local tool functions can only be injected with the default Supabase registry"
        )

    model_router, routing_policy = build_model_router_from_environment(settings)
    if tool_registry is None:
        from dang.integrations.n8n.config import N8nIntegrationSettings

        n8n_settings = N8nIntegrationSettings()
        webhook_url = n8n_settings.webhook_url.strip()
        shared_secret = n8n_settings.shared_secret.get_secret_value()
        if bool(webhook_url) != bool(shared_secret):
            raise RuntimeError(
                "DANG_N8N_WEBHOOK_URL and DANG_N8N_SHARED_SECRET must be configured together"
            )
        if shared_secret and len(shared_secret) < 32:
            raise RuntimeError("DANG_N8N_SHARED_SECRET must contain at least 32 characters")

        registry = SupabaseToolRegistry(supabase_client)
        api_targets = build_api_targets_from_environment(settings)
        mcp_targets = build_mcp_targets_from_environment(settings)
        egress_proxy_url = None
        if webhook_url or api_targets or mcp_targets:
            egress_proxy_url = require_egress_policy_acknowledgement(
                enforced=settings.dang_egress_policy_enforced,
                proxy_url=settings.dang_egress_proxy_url,
            )

        provider_adapters: dict[str, ToolExecutor] = {}
        if local_tools is not None:
            provider_adapters["local"] = LocalFunctionExecutor(local_tools)
        if webhook_url and shared_secret:
            from dang.integrations.n8n import build_adapter as build_n8n_adapter

            provider_adapters["n8n"] = build_n8n_adapter(
                webhook_url=webhook_url,
                shared_secret=shared_secret,
                proxy_url=egress_proxy_url,
            )
        if api_targets:
            provider_adapters["api"] = ApiFunctionExecutor(
                api_targets, proxy_url=egress_proxy_url
            )
        if mcp_targets:
            provider_adapters["mcp"] = McpFunctionExecutor(
                mcp_targets, proxy_url=egress_proxy_url
            )
        executor = ProviderRoutingExecutor(provider_adapters)
    else:
        if tool_executor is None:
            raise ValueError("Custom tool registry and executor must be injected together")
        registry = tool_registry
        executor = tool_executor

    persistence = SupabaseExecutionPersistence(supabase_client)
    dispatcher = ToolDispatcher(
        registry=registry,
        idempotency=InMemoryIdempotencyStore(),
        approvals=_UnavailableApprovalStore(),
        executor=executor,
        execution_persistence=persistence,
    )
    planner = Planner(
        model_router=model_router,
        routing_policy=routing_policy,
    )
    guardrails = GuardrailEngine(tool_registry=registry)
    operation_ledger = None
    operation_worker = None
    if settings.dang_operation_worker_enabled:
        webhook_key = settings.dang_operation_worker_webhook_key.get_secret_value()
        if len(webhook_key) < 32:
            raise RuntimeError(
                "DANG_OPERATION_WORKER_ENABLED requires a 32-character "
                "DANG_OPERATION_WORKER_WEBHOOK_KEY"
            )
        worker_id = settings.dang_operation_worker_id.strip()
        operation_ledger = SupabaseOperationLedger(supabase_client)
        operation_handler = SupabaseToolOperationHandler(
            identity_provider=SupabaseIdentityProvider(supabase_client),
            registry=registry,
            dispatcher=dispatcher,
        )
        operation_worker = OperationOutboxWorker(
            ledger=operation_ledger,
            handler=operation_handler,
            worker_id=worker_id,
        )
    responder = LLMFinalResponseGenerator(
        model_router=model_router,
        routing_policy=routing_policy,
    )
    return AgentCore(
        tool_registry=registry,
        planner=planner,
        guardrails=guardrails,
        dispatcher=dispatcher,
        responder=responder,
        operation_ledger=operation_ledger,
        operation_worker=operation_worker,
        knowledge_search=knowledge_runtime.search,
        harness_policy=build_harness_policy_from_environment(settings),
    )
