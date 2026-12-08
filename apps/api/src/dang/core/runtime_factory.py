from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from uuid import UUID

from dang.audit.logger import AuditEventWriter
from dang.core.agent import AgentCore
from dang.core.durable_recovery import DurableHarnessRecoveryHandler
from dang.core.durable_resume import DurableHarnessResumeCoordinator
from dang.core.durable_run import DurableRunCoordinator
from dang.core.harness import HarnessPolicy
from dang.core.harness_persistence import SupabaseHarnessCheckpointStore
from dang.core.durable_step_journal import DurableStepJournal
from dang.core.harness_runtime import LoggingHarnessEventSink
from dang.core.responder import LLMFinalResponseGenerator
from dang.guardrails.engine import GuardrailEngine
from dang.guardrails.prompt_security import GeminiPromptSecurityGuard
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
from dang.tools.recovery import ExternalExecutionState, RunRecoveryCoordinator
from dang.tools.supabase_execution_persistence import SupabaseExecutionPersistence
from dang.tools.supabase_registry import SupabaseToolRegistry


class _UnavailableApprovalStore(ApprovalStore):
    """Fallback-only store; production approvals are loaded from Supabase persistence."""

    async def get_valid(self, approval_id):
        return None


class _UnverifiedExternalExecutionObserver:
    """Fail-closed observer until provider-specific evidence adapters are configured.

    Unknown external outcomes are quarantined for manual review by the recovery planner;
    this observer never authorizes replay or fabricates successful execution evidence.
    """

    async def get_execution_state(
        self, *, execution_target_ref: str, execution_id: str
    ) -> ExternalExecutionState:
        return ExternalExecutionState(status="unknown")


def _csv_setting(name: str) -> frozenset[str]:
    raw = os.getenv(name, "")
    values = frozenset(value.strip().lower() for value in raw.split(",") if value.strip())
    if not values:
        raise RuntimeError(f"{name} must list the enabled language codes")
    return values


def _bounded_int_setting(
    name: str, *, default: int, minimum: int, maximum: int
) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc
    if not minimum <= value <= maximum:
        raise RuntimeError(f"{name} must be between {minimum} and {maximum}")
    return value


def build_harness_policy_from_environment() -> HarnessPolicy:
    """Load bounded Agent execution limits from trusted server configuration."""
    return HarnessPolicy(
        max_wall_time_seconds=_bounded_int_setting(
            "DANG_HARNESS_MAX_WALL_TIME_SECONDS", default=300, minimum=1, maximum=3600
        ),
        max_steps=_bounded_int_setting(
            "DANG_HARNESS_MAX_STEPS", default=12, minimum=1, maximum=100
        ),
        max_tool_calls=_bounded_int_setting(
            "DANG_HARNESS_MAX_TOOL_CALLS", default=20, minimum=1, maximum=200
        ),
        max_model_calls=_bounded_int_setting(
            "DANG_HARNESS_MAX_MODEL_CALLS", default=30, minimum=1, maximum=300
        ),
        max_total_tokens=_bounded_int_setting(
            "DANG_HARNESS_MAX_TOTAL_TOKENS",
            default=100_000,
            minimum=1,
            maximum=2_000_000
        ),
        max_estimated_cost_microusd=_bounded_int_setting(
            "DANG_HARNESS_MAX_COST_MICROUSD",
            default=5_000_000,
            minimum=1,
            maximum=100_000_000,
        ),
        require_usage_metadata=_bool_setting(
            "DANG_HARNESS_REQUIRE_USAGE_METADATA", False
        ),
        require_cost_metadata=_bool_setting(
            "DANG_HARNESS_REQUIRE_COST_METADATA", False
        ),
    )


def _optional_cost_setting(name: str) -> int | None:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return None
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a non-negative integer") from exc
    if not 0 <= value <= 1_000_000_000_000:
        raise RuntimeError(f"{name} must be between 0 and 1000000000000")
    return value


def _bool_setting(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized not in {"true", "false"}:
        raise RuntimeError(f"{name} must be true or false")
    return normalized == "true"


def build_api_targets_from_environment() -> dict[tuple[UUID, str], ApiTarget]:
    """Load fixed API destinations; secrets are referenced only by server env name."""
    raw = os.getenv("DANG_API_TARGETS_JSON", "").strip()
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

        secret = os.getenv(secret_env, "")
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


def build_mcp_targets_from_environment() -> dict[tuple[UUID, str], McpTarget]:
    """Load fixed MCP endpoints and explicit DANG-tool-to-server-tool bindings."""
    raw = os.getenv("DANG_MCP_TARGETS_JSON", "").strip()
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

        secret = os.getenv(secret_env, "")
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
            input_cost_microusd_per_1k_tokens=_optional_cost_setting(
                "DANG_LLM_GEMINI_INPUT_COST_MICROUSD_PER_1K"
            ),
            output_cost_microusd_per_1k_tokens=_optional_cost_setting(
                "DANG_LLM_GEMINI_OUTPUT_COST_MICROUSD_PER_1K"
            ),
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
            input_cost_microusd_per_1k_tokens=_optional_cost_setting(
                "DANG_LLM_OPENAI_INPUT_COST_MICROUSD_PER_1K"
            ),
            output_cost_microusd_per_1k_tokens=_optional_cost_setting(
                "DANG_LLM_OPENAI_OUTPUT_COST_MICROUSD_PER_1K"
            ),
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
            input_cost_microusd_per_1k_tokens=_optional_cost_setting(
                "DANG_LLM_OLLAMA_INPUT_COST_MICROUSD_PER_1K"
            ),
            output_cost_microusd_per_1k_tokens=_optional_cost_setting(
                "DANG_LLM_OLLAMA_OUTPUT_COST_MICROUSD_PER_1K"
            ),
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



def build_security_classifier_from_environment() -> GeminiPromptSecurityGuard:
    """Build an isolated, no-fallback Gemini security route."""
    if _bool_setting("DANG_LLM_REQUIRE_LOCAL", False) or not _bool_setting(
        "DANG_LLM_ALLOW_CLOUD", True
    ):
        raise RuntimeError(
            "The dedicated Gemini security classifier requires DANG_LLM_ALLOW_CLOUD=true"
        )

    api_key = (
        os.getenv("DANG_LLM_GEMINI_SECURITY_API_KEY", "").strip()
        or os.getenv("DANG_LLM_GEMINI_API_KEY", "").strip()
    )
    if not api_key:
        raise RuntimeError(
            "DANG_LLM_GEMINI_API_KEY or DANG_LLM_GEMINI_SECURITY_API_KEY "
            "is required for the fail-closed security classifier"
        )

    model = os.getenv(
        "DANG_LLM_GEMINI_SECURITY_MODEL", "gemini-3.5-flash-lite"
    ).strip()
    if model != "gemini-3.5-flash-lite":
        raise RuntimeError(
            "DANG_LLM_GEMINI_SECURITY_MODEL is restricted to gemini-3.5-flash-lite"
        )

    capabilities = ProviderCapabilities(
        provider_id="gemini_security",
        model_id=model,
        local=False,
        supported_tasks=frozenset({"security"}),
        supported_languages=_csv_setting("DANG_LLM_LANGUAGES"),
        supports_json_schema=False,
        max_output_tokens=16,
        cost_rank=1,
        latency_rank=1,
        input_cost_microusd_per_1k_tokens=_optional_cost_setting(
            "DANG_LLM_GEMINI_SECURITY_INPUT_COST_MICROUSD_PER_1K"
        ),
        output_cost_microusd_per_1k_tokens=_optional_cost_setting(
            "DANG_LLM_GEMINI_SECURITY_OUTPUT_COST_MICROUSD_PER_1K"
        ),
    )
    provider = GeminiProvider(
        model=model,
        api_key=api_key,
        capabilities=capabilities,
        provider_id="gemini_security",
    )
    router = ModelRouter({"gemini_security": provider})
    policy = ModelRoutingPolicy(
        preferred_provider_ids=("gemini_security",),
        allowed_provider_ids=frozenset({"gemini_security"}),
        allow_cloud=True,
        require_local=False,
        allow_fallback=False,
    )
    return GeminiPromptSecurityGuard(
        model_router=router,
        routing_policy=policy,
    )


def build_agent_core_runtime(
    *,
    supabase_client: SupabaseRestClient,
    knowledge_runtime: KnowledgeRuntime,
    tool_registry: ToolRegistry | None = None,
    tool_executor: ToolExecutor | None = None,
    local_tools: Mapping[str, LocalTool] | None = None,
) -> AgentCore:
    """Build Agent Core with a Supabase registry and optional provider adapters.

    Injected registries must enforce organization scoping and return only trusted,
    policy-complete tool definitions. Local functions are explicit server-side
    allowlists and can be added only to the default Supabase registry runtime.
    """
    if (tool_registry is None) != (tool_executor is None):
        raise ValueError("Custom tool registry and executor must be injected together")
    if local_tools is not None and tool_registry is not None:
        raise ValueError(
            "Local tool functions can only be injected with the default Supabase registry"
        )

    model_router, routing_policy = build_model_router_from_environment()
    security_classifier = build_security_classifier_from_environment()
    if tool_registry is None:
        registry = SupabaseToolRegistry(supabase_client)
        api_targets = build_api_targets_from_environment()
        mcp_targets = build_mcp_targets_from_environment()
        egress_proxy_url = None
        if api_targets or mcp_targets:
            egress_proxy_url = require_egress_policy_acknowledgement()

        provider_adapters: dict[str, ToolExecutor] = {}
        if local_tools is not None:
            provider_adapters["local"] = LocalFunctionExecutor(local_tools)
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
        audit_writer=AuditEventWriter(supabase_client),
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
            audit_writer=dispatcher._audit_writer,
        )
    responder = LLMFinalResponseGenerator(
        model_router=model_router,
        routing_policy=routing_policy,
    )

    durable_dependencies = {}
    if _bool_setting("DANG_DURABLE_HARNESS_ENABLED", False):
        worker_id = os.getenv(
            "DANG_DURABLE_HARNESS_WORKER_ID", "dang-agent-core"
        ).strip()
        if not worker_id or len(worker_id) > 128:
            raise RuntimeError(
                "DANG_DURABLE_HARNESS_WORKER_ID must contain 1 to 128 characters"
            )
        run_coordinator = DurableRunCoordinator(
            store=persistence,
            worker_id=worker_id,
            lease_seconds=_bounded_int_setting(
                "DANG_DURABLE_HARNESS_LEASE_SECONDS",
                default=120,
                minimum=15,
                maximum=300,
            ),
        )
        checkpoint_store = SupabaseHarnessCheckpointStore(persistence)
        resume_coordinator = DurableHarnessResumeCoordinator(checkpoint_store)
        recovery_coordinator = RunRecoveryCoordinator(
            persistence=persistence,
            observer=_UnverifiedExternalExecutionObserver(),
        )
        durable_dependencies = {
            "durable_run_coordinator": run_coordinator,
            "durable_step_journal": DurableStepJournal(persistence),
            "durable_resume_coordinator": resume_coordinator,
            "durable_recovery_handler": DurableHarnessRecoveryHandler(
                run_coordinator=run_coordinator,
                recovery_coordinator=recovery_coordinator,
                resume_coordinator=resume_coordinator,
                persistence=persistence,
            ),
        }

    return AgentCore(
        tool_registry=registry,
        planner=planner,
        guardrails=guardrails,
        dispatcher=dispatcher,
        responder=responder,
        operation_ledger=operation_ledger,
        operation_worker=operation_worker,
        knowledge_search=knowledge_runtime.search,
        harness_policy=build_harness_policy_from_environment(),
        harness_observer=LoggingHarnessEventSink(),
        security_classifier=security_classifier,
        require_security_classifier=True,
        **durable_dependencies,
    )
