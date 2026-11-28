from __future__ import annotations

import os

from dang.core.agent import AgentCore
from dang.core.responder import LLMFinalResponseGenerator
from dang.guardrails.engine import GuardrailEngine
from dang.integrations.supabase_rest import SupabaseRestClient
from dang.knowledge.runtime import KnowledgeRuntime
from dang.planner.planner import Planner
from dang.providers.contracts import ProviderCapabilities
from dang.providers.gemini import GeminiProvider
from dang.providers.routing import ModelRouter, ModelRoutingPolicy
from dang.tools.adapters.n8n import N8nAdapter
from dang.tools.approvals import ApprovalStore
from dang.tools.dispatcher import ToolDispatcher
from dang.tools.idempotency import InMemoryIdempotencyStore
from dang.tools.supabase_execution_persistence import SupabaseExecutionPersistence
from dang.tools.supabase_registry import SupabaseToolRegistry


class _UnavailableApprovalStore(ApprovalStore):
    """Fallback-only store; production approvals are loaded from Supabase persistence."""

    async def get_valid(self, approval_id):
        return None


def _bool_setting(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized not in {"true", "false"}:
        raise RuntimeError(f"{name} must be true or false")
    return normalized == "true"


def build_model_router_from_environment() -> tuple[ModelRouter, ModelRoutingPolicy]:
    """Build the production LLM router with Google Gemini as the only provider."""
    tasks = frozenset({"planning", "response", "summarization"})
    max_output_tokens = int(os.getenv("DANG_LLM_MAX_OUTPUT_TOKENS", "8192"))
    if not 1 <= max_output_tokens <= 65536:
        raise RuntimeError("DANG_LLM_MAX_OUTPUT_TOKENS is outside the supported range")

    gemini_key = (
        os.getenv("DANG_LLM_GEMINI_API_KEY", "").strip()
        or os.getenv("GEMINI_API_KEY", "").strip()
    )
    gemini_model = os.getenv(
        "DANG_LLM_GEMINI_MODEL", "gemini-3.1-flash-lite"
    ).strip()
    if not gemini_key:
        raise RuntimeError("DANG_LLM_GEMINI_API_KEY or GEMINI_API_KEY must be configured")
    if not gemini_model:
        raise RuntimeError("DANG_LLM_GEMINI_MODEL must be configured")

    capabilities = ProviderCapabilities(
        provider_id="gemini",
        model_id=gemini_model,
        local=False,
        supported_tasks=tasks,
        supported_languages=frozenset({"*"}),
        supports_json_schema=True,
        max_output_tokens=max_output_tokens,
        cost_rank=1,
        latency_rank=2,
    )
    providers = {
        "gemini": GeminiProvider(
            model=gemini_model,
            api_key=gemini_key,
            capabilities=capabilities,
        )
    }

    require_local = _bool_setting("DANG_LLM_REQUIRE_LOCAL", False)
    allow_cloud = _bool_setting("DANG_LLM_ALLOW_CLOUD", True)
    if require_local or not allow_cloud:
        raise RuntimeError(
            "The active DANG model policy is Google Gemini cloud-only; "
            "local-only routing is not configured"
        )

    router = ModelRouter(providers)
    policy = ModelRoutingPolicy(
        preferred_provider_ids=("gemini",),
        allowed_provider_ids=frozenset({"gemini"}),
        allow_cloud=True,
        require_local=False,
        allow_fallback=False,
    )
    return router, policy


def build_agent_core_runtime(
    *,
    supabase_client: SupabaseRestClient,
    knowledge_runtime: KnowledgeRuntime,
) -> AgentCore:
    webhook_url = os.getenv("DANG_N8N_WEBHOOK_URL", "").strip()
    shared_secret = os.getenv("DANG_N8N_SHARED_SECRET", "")
    if not webhook_url or len(shared_secret) < 32:
        raise RuntimeError(
            "DANG_N8N_WEBHOOK_URL and a 32-character DANG_N8N_SHARED_SECRET are required"
        )

    model_router, routing_policy = build_model_router_from_environment()
    registry = SupabaseToolRegistry(supabase_client)
    persistence = SupabaseExecutionPersistence(supabase_client)
    dispatcher = ToolDispatcher(
        registry=registry,
        idempotency=InMemoryIdempotencyStore(),
        approvals=_UnavailableApprovalStore(),
        executor=N8nAdapter(
            webhook_url=webhook_url,
            shared_secret=shared_secret,
        ),
        execution_persistence=persistence,
    )
    planner = Planner(
        model_router=model_router,
        routing_policy=routing_policy,
    )
    guardrails = GuardrailEngine(tool_registry=registry)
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
        knowledge_search=knowledge_runtime.search,
    )
