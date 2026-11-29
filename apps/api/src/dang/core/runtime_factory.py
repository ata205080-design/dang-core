from __future__ import annotations

import os

from dang.core.agent import AgentCore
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
from dang.tools.adapters.n8n import N8nAdapter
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


def _csv_setting(name: str) -> frozenset[str]:
    raw = os.getenv(name, "")
    values = frozenset(value.strip().lower() for value in raw.split(",") if value.strip())
    if not values:
        raise RuntimeError(f"{name} must list the enabled language codes")
    return values


def _bool_setting(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized not in {"true", "false"}:
        raise RuntimeError(f"{name} must be true or false")
    return normalized == "true"


def build_model_router_from_environment() -> tuple[ModelRouter, ModelRoutingPolicy]:
    languages = _csv_setting("DANG_LLM_LANGUAGES")
    tasks = frozenset({"planning", "response", "summarization"})
    max_output_tokens = int(os.getenv("DANG_LLM_MAX_OUTPUT_TOKENS", "8192"))
    if not 1 <= max_output_tokens <= 65536:
        raise RuntimeError("DANG_LLM_MAX_OUTPUT_TOKENS is outside the supported range")

    providers = {}
    gemini_key = os.getenv("DANG_LLM_GEMINI_API_KEY", "").strip()
    gemini_model = os.getenv("DANG_LLM_GEMINI_MODEL", "").strip()
    if gemini_key or gemini_model:
        if not gemini_key or not gemini_model:
            raise RuntimeError(
                "Both DANG_LLM_GEMINI_API_KEY and DANG_LLM_GEMINI_MODEL are required"
            )
        capabilities = ProviderCapabilities(
            provider_id="gemini",
            model_id=gemini_model,
            local=False,
            supported_tasks=tasks,
            supported_languages=languages,
            supports_json_schema=True,
            max_output_tokens=max_output_tokens,
            cost_rank=1,
            latency_rank=2,
        )
        providers["gemini"] = GeminiProvider(
            model=gemini_model,
            api_key=gemini_key,
            capabilities=capabilities,
        )

    openai_base = os.getenv("DANG_LLM_OPENAI_BASE_URL", "").strip()
    openai_model = os.getenv("DANG_LLM_OPENAI_MODEL", "").strip()
    openai_key = os.getenv("DANG_LLM_OPENAI_API_KEY", "").strip() or None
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
        )
        providers["openai"] = OpenAICompatibleProvider(
            base_url=openai_base,
            model=openai_model,
            provider_id="openai",
            api_key=openai_key,
            capabilities=capabilities,
        )

    ollama_base = os.getenv("DANG_LLM_OLLAMA_BASE_URL", "").strip()
    ollama_model = os.getenv("DANG_LLM_OLLAMA_MODEL", "").strip()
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
        )
        providers["ollama"] = OllamaProvider(
            base_url=ollama_base,
            model=ollama_model,
            capabilities=capabilities,
        )

    if not providers:
        raise RuntimeError("At least one DANG LLM provider must be configured")

    require_local = _bool_setting("DANG_LLM_REQUIRE_LOCAL", False)
    allow_cloud = _bool_setting("DANG_LLM_ALLOW_CLOUD", True)
    if (require_local or not allow_cloud) and not any(
        provider.capabilities.local for provider in providers.values()
    ):
        raise RuntimeError("Local-only model policy requires a configured local provider")

    preferred = tuple(
        value.strip()
        for value in os.getenv(
            "DANG_LLM_PREFERRED_PROVIDERS", "gemini,ollama,openai"
        ).split(",")
        if value.strip()
    )
    allowed_raw = os.getenv("DANG_LLM_ALLOWED_PROVIDERS", "").strip()
    allowed = (
        frozenset(value.strip() for value in allowed_raw.split(",") if value.strip())
        if allowed_raw
        else None
    )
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
) -> AgentCore:
    """Build Agent Core; custom registry/executor pairs replace the default n8n path.

    Injected registries must enforce organization scoping and return only trusted,
    policy-complete tool definitions. The default production path remains Supabase+n8n.
    """
    if (tool_registry is None) != (tool_executor is None):
        raise ValueError("Custom tool registry and executor must be injected together")

    model_router, routing_policy = build_model_router_from_environment()
    if tool_registry is None:
        webhook_url = os.getenv("DANG_N8N_WEBHOOK_URL", "").strip()
        shared_secret = os.getenv("DANG_N8N_SHARED_SECRET", "")
        if not webhook_url or len(shared_secret) < 32:
            raise RuntimeError(
                "DANG_N8N_WEBHOOK_URL and a 32-character DANG_N8N_SHARED_SECRET are required"
            )
        registry = SupabaseToolRegistry(supabase_client)
        executor = N8nAdapter(
            webhook_url=webhook_url,
            shared_secret=shared_secret,
        )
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
    if _bool_setting("DANG_OPERATION_WORKER_ENABLED", False):
        webhook_key = os.getenv("DANG_OPERATION_WORKER_WEBHOOK_KEY", "")
        if len(webhook_key) < 32:
            raise RuntimeError(
                "DANG_OPERATION_WORKER_ENABLED requires a 32-character "
                "DANG_OPERATION_WORKER_WEBHOOK_KEY"
            )
        worker_id = os.getenv("DANG_OPERATION_WORKER_ID", "dang-operation-worker").strip()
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
    )
