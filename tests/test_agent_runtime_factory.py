import json
from uuid import UUID

import pytest

from dang.core.runtime_factory import (
    build_agent_core_runtime,
    build_harness_policy_from_environment,
    build_model_router_from_environment,
    build_security_classifier_from_environment,
)
from dang.tools.adapters.api import ApiFunctionExecutor
from dang.tools.adapters.local import LocalFunctionExecutor
from dang.tools.adapters.mcp import McpFunctionExecutor
from dang.tools.adapters.routing import ProviderRoutingExecutor
from dang.tools.registry import InMemoryToolRegistry


class KnowledgeRuntimeFake:
    def __init__(self) -> None:
        self.search = object()


class CustomToolExecutor:
    async def execute(self, payload):
        return {"status": "succeeded"}


def configure_gemini(monkeypatch) -> None:
    monkeypatch.setenv("DANG_EGRESS_POLICY_ENFORCED", "true")
    monkeypatch.setenv("DANG_EGRESS_PROXY_URL", "http://127.0.0.1:3128")
    monkeypatch.setenv("DANG_LLM_GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("DANG_LLM_GEMINI_MODEL", "gemini-test")
    monkeypatch.setenv("DANG_LLM_LANGUAGES", "fa,en,ar")
    monkeypatch.delenv("DANG_API_TARGETS_JSON", raising=False)
    monkeypatch.delenv("DANG_MCP_TARGETS_JSON", raising=False)


def test_model_router_factory_requires_explicit_language_configuration(monkeypatch) -> None:
    monkeypatch.setenv("DANG_LLM_GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("DANG_LLM_GEMINI_MODEL", "gemini-test")
    monkeypatch.delenv("DANG_LLM_LANGUAGES", raising=False)
    with pytest.raises(RuntimeError, match="DANG_LLM_LANGUAGES"):
        build_model_router_from_environment()


def test_model_router_factory_builds_gemini_provider_and_local_only_policy(monkeypatch) -> None:
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_LLM_OLLAMA_BASE_URL", "http://localhost:11434")
    monkeypatch.setenv("DANG_LLM_OLLAMA_MODEL", "qwen-test")
    monkeypatch.setenv("DANG_LLM_REQUIRE_LOCAL", "true")
    router, policy = build_model_router_from_environment()
    assert set(router._providers) == {"gemini", "ollama"}
    assert policy.require_local is True
    assert policy.allow_cloud is False


def test_agent_runtime_factory_starts_without_external_execution_provider(monkeypatch):
    configure_gemini(monkeypatch)

    runtime = build_agent_core_runtime(
        supabase_client=object(),
        knowledge_runtime=KnowledgeRuntimeFake(),
    )

    assert isinstance(runtime._dispatcher._executor, ProviderRoutingExecutor)
    assert runtime._dispatcher._executor._adapters == {}



def test_agent_runtime_factory_fails_closed_for_remote_tools_without_egress_policy(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_EGRESS_POLICY_ENFORCED", "false")
    monkeypatch.setenv("DANG_API_SECRET_INVENTORY", "inventory-secret-value-123")
    monkeypatch.setenv(
        "DANG_API_TARGETS_JSON",
        json.dumps(
            [
                {
                    "organization_id": "00000000-0000-4000-8000-000000000001",
                    "target_ref": "inventory-api-v1",
                    "url": "https://inventory.example.com/v1/tools/execute",
                    "allowed_hostname": "inventory.example.com",
                    "auth_header_name": "X-API-Key",
                    "secret_env": "DANG_API_SECRET_INVENTORY",
                }
            ]
        ),
    )

    with pytest.raises(RuntimeError, match="DANG_EGRESS_POLICY_ENFORCED=true"):
        build_agent_core_runtime(
            supabase_client=object(),
            knowledge_runtime=KnowledgeRuntimeFake(),
        )


def test_agent_runtime_factory_rejects_api_target_with_unknown_secret_reference(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv(
        "DANG_API_TARGETS_JSON",
        json.dumps(
            [
                {
                    "organization_id": "00000000-0000-4000-8000-000000000001",
                    "target_ref": "inventory-api-v1",
                    "url": "https://inventory.example.com/v1/tools/execute",
                    "allowed_hostname": "inventory.example.com",
                    "auth_header_name": "X-API-Key",
                    "secret_env": "SUPABASE_SECRET_KEY",
                }
            ]
        ),
    )

    with pytest.raises(RuntimeError, match="secret environment name"):
        build_agent_core_runtime(
            supabase_client=object(),
            knowledge_runtime=KnowledgeRuntimeFake(),
        )


def test_agent_runtime_factory_accepts_custom_registry_and_executor(monkeypatch):
    configure_gemini(monkeypatch)
    registry = InMemoryToolRegistry([])
    executor = CustomToolExecutor()

    runtime = build_agent_core_runtime(
        supabase_client=object(),
        knowledge_runtime=KnowledgeRuntimeFake(),
        tool_registry=registry,
        tool_executor=executor,
    )

    assert runtime._tool_registry is registry
    assert runtime._dispatcher._executor is executor


def test_agent_runtime_factory_registers_explicit_local_tools(monkeypatch):
    configure_gemini(monkeypatch)

    async def read_inventory(arguments, context):
        return {"available": 5}

    runtime = build_agent_core_runtime(
        supabase_client=object(),
        knowledge_runtime=KnowledgeRuntimeFake(),
        local_tools={"local.inventory.read": read_inventory},
    )

    adapters = runtime._dispatcher._executor._adapters
    assert set(adapters) == {"local"}
    assert isinstance(adapters["local"], LocalFunctionExecutor)
    assert set(adapters["local"]._tools) == {"local.inventory.read"}


def test_agent_runtime_factory_rejects_local_tools_with_custom_registry(monkeypatch):
    configure_gemini(monkeypatch)

    async def read_inventory(arguments, context):
        return {"available": 5}

    with pytest.raises(ValueError, match="default Supabase registry"):
        build_agent_core_runtime(
            supabase_client=object(),
            knowledge_runtime=KnowledgeRuntimeFake(),
            tool_registry=InMemoryToolRegistry([]),
            tool_executor=CustomToolExecutor(),
            local_tools={"local.inventory.read": read_inventory},
        )


def test_agent_runtime_factory_requires_registry_and_executor_together(monkeypatch):
    configure_gemini(monkeypatch)
    with pytest.raises(ValueError, match="injected together"):
        build_agent_core_runtime(
            supabase_client=object(),
            knowledge_runtime=KnowledgeRuntimeFake(),
            tool_registry=InMemoryToolRegistry([]),
        )


def test_operation_worker_runtime_is_disabled_by_default(monkeypatch) -> None:
    configure_gemini(monkeypatch)
    monkeypatch.delenv("DANG_OPERATION_WORKER_ENABLED", raising=False)
    monkeypatch.delenv("DANG_OPERATION_WORKER_WEBHOOK_KEY", raising=False)

    runtime = build_agent_core_runtime(
        supabase_client=object(),
        knowledge_runtime=KnowledgeRuntimeFake(),
    )

    assert runtime._operation_ledger is None
    assert runtime._operation_worker is None


def test_operation_worker_runtime_requires_a_strong_manual_trigger_key(monkeypatch) -> None:
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_OPERATION_WORKER_ENABLED", "true")
    monkeypatch.setenv("DANG_OPERATION_WORKER_WEBHOOK_KEY", "short")

    with pytest.raises(RuntimeError, match="32-character"):
        build_agent_core_runtime(
            supabase_client=object(),
            knowledge_runtime=KnowledgeRuntimeFake(),
        )


def test_operation_worker_runtime_is_constructed_only_when_explicitly_enabled(monkeypatch) -> None:
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_OPERATION_WORKER_ENABLED", "true")
    monkeypatch.setenv("DANG_OPERATION_WORKER_WEBHOOK_KEY", "k" * 40)
    monkeypatch.setenv("DANG_OPERATION_WORKER_ID", "test-operation-worker")

    runtime = build_agent_core_runtime(
        supabase_client=object(),
        knowledge_runtime=KnowledgeRuntimeFake(),
    )

    from dang.tools.operation_ledger import SupabaseOperationLedger
    from dang.tools.operation_worker import OperationOutboxWorker

    assert isinstance(runtime._operation_ledger, SupabaseOperationLedger)
    assert isinstance(runtime._operation_worker, OperationOutboxWorker)
    assert runtime._operation_worker._worker_id == "test-operation-worker"


def test_agent_runtime_factory_adds_tenant_scoped_mcp_targets(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_MCP_SECRET_INVENTORY", "inventory-mcp-secret-value-123")
    monkeypatch.setenv(
        "DANG_MCP_TARGETS_JSON",
        json.dumps(
            [
                {
                    "organization_id": "00000000-0000-4000-8000-000000000001",
                    "target_ref": "mcp-inventory-v1",
                    "url": "https://mcp.example.com/mcp",
                    "allowed_hostname": "mcp.example.com",
                    "auth_header_name": "Authorization",
                    "secret_env": "DANG_MCP_SECRET_INVENTORY",
                    "tool_bindings": {
                        "inventory.adjust": "adjust_stock",
                        "inventory.read": "read_stock",
                    },
                }
            ]
        ),
    )

    runtime = build_agent_core_runtime(
        supabase_client=object(),
        knowledge_runtime=KnowledgeRuntimeFake(),
    )

    executor = runtime._dispatcher._executor
    assert isinstance(executor, ProviderRoutingExecutor)
    assert isinstance(executor._adapters["mcp"], McpFunctionExecutor)
    target = executor._adapters["mcp"]._targets[
        (UUID("00000000-0000-4000-8000-000000000001"), "mcp-inventory-v1")
    ]
    assert target.tool_bindings == {
        "inventory.adjust": "adjust_stock",
        "inventory.read": "read_stock",
    }
    assert "inventory-mcp-secret-value-123" not in repr(target)


def test_agent_runtime_factory_runs_api(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_API_SECRET_INVENTORY", "inventory-secret-value-123")
    monkeypatch.setenv(
        "DANG_API_TARGETS_JSON",
        json.dumps(
            [
                {
                    "organization_id": "00000000-0000-4000-8000-000000000001",
                    "target_ref": "inventory-api-v1",
                    "url": "https://inventory.example.com/v1/tools/execute",
                    "allowed_hostname": "inventory.example.com",
                    "auth_header_name": "X-API-Key",
                    "secret_env": "DANG_API_SECRET_INVENTORY",
                }
            ]
        ),
    )

    runtime = build_agent_core_runtime(
        supabase_client=object(),
        knowledge_runtime=KnowledgeRuntimeFake(),
    )

    adapters = runtime._dispatcher._executor._adapters
    assert isinstance(adapters["api"], ApiFunctionExecutor)


def test_agent_runtime_factory_runs_mcp(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_MCP_SECRET_INVENTORY", "inventory-mcp-secret-value-123")
    monkeypatch.setenv(
        "DANG_MCP_TARGETS_JSON",
        json.dumps(
            [
                {
                    "organization_id": "00000000-0000-4000-8000-000000000001",
                    "target_ref": "mcp-inventory-v1",
                    "url": "https://mcp.example.com/mcp",
                    "allowed_hostname": "mcp.example.com",
                    "auth_header_name": "Authorization",
                    "secret_env": "DANG_MCP_SECRET_INVENTORY",
                    "tool_bindings": {"inventory.adjust": "adjust_stock"},
                }
            ]
        ),
    )

    runtime = build_agent_core_runtime(
        supabase_client=object(),
        knowledge_runtime=KnowledgeRuntimeFake(),
    )

    adapters = runtime._dispatcher._executor._adapters
    assert set(adapters) == {"mcp"}
    assert isinstance(adapters["mcp"], McpFunctionExecutor)


def test_agent_runtime_factory_rejects_mcp_secret_outside_managed_namespace(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv(
        "DANG_MCP_TARGETS_JSON",
        json.dumps(
            [
                {
                    "organization_id": "00000000-0000-4000-8000-000000000001",
                    "target_ref": "mcp-inventory-v1",
                    "url": "https://mcp.example.com/mcp",
                    "allowed_hostname": "mcp.example.com",
                    "auth_header_name": "Authorization",
                    "secret_env": "SUPABASE_SERVICE_ROLE_KEY",
                    "tool_bindings": {"inventory.adjust": "adjust_stock"},
                }
            ]
        ),
    )

    with pytest.raises(RuntimeError, match="secret reference"):
        build_agent_core_runtime(
            supabase_client=object(),
            knowledge_runtime=KnowledgeRuntimeFake(),
        )


def test_harness_policy_factory_loads_bounded_server_settings(monkeypatch):
    monkeypatch.setenv("DANG_HARNESS_MAX_WALL_TIME_SECONDS", "120")
    monkeypatch.setenv("DANG_HARNESS_MAX_TOOL_CALLS", "7")
    monkeypatch.setenv("DANG_HARNESS_MAX_TOTAL_TOKENS", "50000")
    monkeypatch.setenv("DANG_HARNESS_REQUIRE_USAGE_METADATA", "true")
    monkeypatch.setenv("DANG_HARNESS_REQUIRE_COST_METADATA", "true")
    policy = build_harness_policy_from_environment()
    assert policy.max_wall_time_seconds == 120
    assert policy.max_tool_calls == 7
    assert policy.max_total_tokens == 50000
    assert policy.require_usage_metadata is True
    assert policy.require_cost_metadata is True


def test_harness_policy_factory_rejects_out_of_range_settings(monkeypatch):
    monkeypatch.setenv("DANG_HARNESS_MAX_TOOL_CALLS", "999")
    with pytest.raises(RuntimeError, match="between 1 and 200"):
        build_harness_policy_from_environment()


def test_model_router_factory_loads_explicit_provider_pricing(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_LLM_GEMINI_INPUT_COST_MICROUSD_PER_1K", "1250")
    monkeypatch.setenv("DANG_LLM_GEMINI_OUTPUT_COST_MICROUSD_PER_1K", "5000")
    router, _ = build_model_router_from_environment()
    capabilities = router._providers["gemini"].capabilities
    assert capabilities.input_cost_microusd_per_1k_tokens == 1250
    assert capabilities.output_cost_microusd_per_1k_tokens == 5000


def test_model_router_factory_rejects_unbounded_provider_pricing(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_LLM_GEMINI_INPUT_COST_MICROUSD_PER_1K", "9999999999999999")
    with pytest.raises(RuntimeError, match="between 0 and"):
        build_model_router_from_environment()

def test_durable_harness_runtime_is_disabled_by_default(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.delenv("DANG_DURABLE_HARNESS_ENABLED", raising=False)

    runtime = build_agent_core_runtime(
        supabase_client=object(),
        knowledge_runtime=KnowledgeRuntimeFake(),
    )

    assert runtime.durable_harness_configured is False


def test_durable_harness_runtime_wires_all_dependencies_only_when_enabled(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_DURABLE_HARNESS_ENABLED", "true")
    monkeypatch.setenv("DANG_DURABLE_HARNESS_WORKER_ID", "test-agent-worker")
    monkeypatch.setenv("DANG_DURABLE_HARNESS_LEASE_SECONDS", "90")

    runtime = build_agent_core_runtime(
        supabase_client=object(),
        knowledge_runtime=KnowledgeRuntimeFake(),
    )

    from dang.core.durable_recovery import DurableHarnessRecoveryHandler
    from dang.core.durable_resume import DurableHarnessResumeCoordinator
    from dang.core.durable_run import DurableRunCoordinator
    from dang.core.durable_step_journal import DurableStepJournal

    assert runtime.durable_harness_configured is True
    assert isinstance(runtime._durable_recovery_handler, DurableHarnessRecoveryHandler)
    assert isinstance(runtime._durable_run_coordinator, DurableRunCoordinator)
    assert isinstance(runtime._durable_step_journal, DurableStepJournal)
    assert isinstance(runtime._durable_resume_coordinator, DurableHarnessResumeCoordinator)
    assert runtime._durable_run_coordinator._worker_id == "test-agent-worker"
    assert runtime._durable_run_coordinator._lease_seconds == 90


@pytest.mark.parametrize("value", ["", "worker-" + "x" * 130])
def test_durable_harness_runtime_rejects_invalid_worker_identity(monkeypatch, value):
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_DURABLE_HARNESS_ENABLED", "true")
    monkeypatch.setenv("DANG_DURABLE_HARNESS_WORKER_ID", value)

    with pytest.raises(RuntimeError, match="DANG_DURABLE_HARNESS_WORKER_ID"):
        build_agent_core_runtime(
            supabase_client=object(),
            knowledge_runtime=KnowledgeRuntimeFake(),
        )


def test_durable_harness_runtime_rejects_invalid_lease_duration(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_DURABLE_HARNESS_ENABLED", "true")
    monkeypatch.setenv("DANG_DURABLE_HARNESS_LEASE_SECONDS", "10")

    with pytest.raises(RuntimeError, match="between 15 and 300"):
        build_agent_core_runtime(
            supabase_client=object(),
            knowledge_runtime=KnowledgeRuntimeFake(),
        )


def test_security_classifier_factory_uses_dedicated_gemini_flash_lite_without_fallback(monkeypatch):
    configure_gemini(monkeypatch)
    classifier = build_security_classifier_from_environment()
    router = classifier._model_router
    assert set(router._providers) == {"gemini_security"}
    provider = router._providers["gemini_security"]
    assert provider.capabilities.model_id == "gemini-3.5-flash-lite"
    assert provider.capabilities.supported_tasks == frozenset({"security"})
    assert classifier._routing_policy.allowed_provider_ids == frozenset({"gemini_security"})
    assert classifier._routing_policy.allow_fallback is False


def test_security_classifier_uses_its_own_pricing_metadata(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_LLM_GEMINI_INPUT_COST_MICROUSD_PER_1K", "100")
    monkeypatch.setenv("DANG_LLM_GEMINI_OUTPUT_COST_MICROUSD_PER_1K", "200")

    classifier = build_security_classifier_from_environment()
    capabilities = classifier._model_router._providers["gemini_security"].capabilities
    assert capabilities.input_cost_microusd_per_1k_tokens is None
    assert capabilities.output_cost_microusd_per_1k_tokens is None

    monkeypatch.setenv("DANG_LLM_GEMINI_SECURITY_INPUT_COST_MICROUSD_PER_1K", "11")
    monkeypatch.setenv("DANG_LLM_GEMINI_SECURITY_OUTPUT_COST_MICROUSD_PER_1K", "22")
    classifier = build_security_classifier_from_environment()
    capabilities = classifier._model_router._providers["gemini_security"].capabilities
    assert capabilities.input_cost_microusd_per_1k_tokens == 11
    assert capabilities.output_cost_microusd_per_1k_tokens == 22


def test_security_classifier_factory_rejects_any_non_dedicated_model(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_LLM_GEMINI_SECURITY_MODEL", "gemini-3.8-flash")
    with pytest.raises(RuntimeError, match="restricted to gemini-3.5-flash-lite"):
        build_security_classifier_from_environment()


def test_security_classifier_factory_requires_gemini_key_and_cloud_policy(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.delenv("DANG_LLM_GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("DANG_LLM_GEMINI_SECURITY_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="required for the fail-closed security classifier"):
        build_security_classifier_from_environment()

    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_LLM_ALLOW_CLOUD", "false")
    with pytest.raises(RuntimeError, match="requires DANG_LLM_ALLOW_CLOUD=true"):
        build_security_classifier_from_environment()


def test_agent_runtime_factory_requires_and_wires_prompt_security_classifier(monkeypatch):
    configure_gemini(monkeypatch)
    runtime = build_agent_core_runtime(
        supabase_client=object(),
        knowledge_runtime=KnowledgeRuntimeFake(),
    )
    assert runtime._require_security_classifier is True
    assert runtime._security_classifier is not None



def test_agent_runtime_factory_injects_shared_audit_writer(monkeypatch):
    configure_gemini(monkeypatch)
    from dang.audit.logger import AuditEventWriter

    runtime = build_agent_core_runtime(
        supabase_client=object(),
        knowledge_runtime=KnowledgeRuntimeFake(),
    )

    assert isinstance(runtime._dispatcher._audit_writer, AuditEventWriter)



def test_agent_runtime_factory_shares_audit_writer_with_operation_worker(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_OPERATION_WORKER_ENABLED", "true")
    monkeypatch.setenv("DANG_OPERATION_WORKER_WEBHOOK_KEY", "x" * 40)
    from dang.audit.logger import AuditEventWriter

    runtime = build_agent_core_runtime(
        supabase_client=object(),
        knowledge_runtime=KnowledgeRuntimeFake(),
    )

    assert isinstance(runtime._operation_worker._audit_writer, AuditEventWriter)
    assert runtime._operation_worker._audit_writer is runtime._dispatcher._audit_writer
