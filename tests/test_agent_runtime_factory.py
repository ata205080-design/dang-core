import json
from uuid import UUID

import pytest

from dang.core.config import get_settings
from dang.core.runtime_factory import (
    build_agent_core_runtime,
    build_api_targets_from_environment,
    build_mcp_targets_from_environment,
    build_harness_policy_from_environment,
    build_model_router_from_environment,
)
from dang.tools.adapters.api import ApiFunctionExecutor
from dang.tools.adapters.local import LocalFunctionExecutor
from dang.tools.adapters.mcp import McpFunctionExecutor
from dang.tools.adapters.n8n import N8nAdapter
from dang.tools.adapters.routing import ProviderRoutingExecutor
from dang.tools.registry import InMemoryToolRegistry
from dang.tools.supabase_execution_persistence import SupabaseExecutionPersistence
from dang.tools.supabase_registry import SupabaseToolRegistry


class KnowledgeRuntimeFake:
    def __init__(self) -> None:
        self.search = object()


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
    monkeypatch.delenv("DANG_N8N_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("DANG_N8N_SHARED_SECRET", raising=False)

    runtime = build_agent_core_runtime(
        supabase_client=object(),
        knowledge_runtime=KnowledgeRuntimeFake(),
    )

    assert isinstance(runtime._dispatcher._executor, ProviderRoutingExecutor)
    assert runtime._dispatcher._executor._adapters == {}



def test_agent_runtime_factory_fails_closed_for_remote_tools_without_egress_policy(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_EGRESS_POLICY_ENFORCED", "false")
    monkeypatch.setenv(
        "DANG_N8N_WEBHOOK_URL", "https://n8n.example/webhook/dang-tool-execute"
    )
    monkeypatch.setenv("DANG_N8N_SHARED_SECRET", "s" * 40)

    with pytest.raises(RuntimeError, match="DANG_EGRESS_POLICY_ENFORCED=true"):
        build_agent_core_runtime(
            supabase_client=object(),
            knowledge_runtime=KnowledgeRuntimeFake(),
        )


def test_agent_runtime_factory_rejects_partial_n8n_configuration(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv(
        "DANG_N8N_WEBHOOK_URL", "https://n8n.example/webhook/dang-tool-execute"
    )
    monkeypatch.delenv("DANG_N8N_SHARED_SECRET", raising=False)

    with pytest.raises(RuntimeError, match="configured together"):
        build_agent_core_runtime(
            supabase_client=object(),
            knowledge_runtime=KnowledgeRuntimeFake(),
        )


def test_agent_runtime_factory_rejects_insecure_n8n_webhook(monkeypatch) -> None:
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_N8N_WEBHOOK_URL", "http://n8n.example/webhook/dang")
    monkeypatch.setenv("DANG_N8N_SHARED_SECRET", "x" * 40)
    with pytest.raises(ValueError, match="HTTPS"):
        build_agent_core_runtime(
            supabase_client=object(),
            knowledge_runtime=KnowledgeRuntimeFake(),
        )


def test_agent_runtime_factory_injects_durable_n8n_execution_path(monkeypatch) -> None:
    configure_gemini(monkeypatch)
    monkeypatch.setenv(
        "DANG_N8N_WEBHOOK_URL", "https://n8n.example/webhook/dang-tool-execute"
    )
    monkeypatch.setenv("DANG_N8N_SHARED_SECRET", "x" * 40)

    runtime = build_agent_core_runtime(
        supabase_client=object(),
        knowledge_runtime=KnowledgeRuntimeFake(),
    )

    assert isinstance(runtime._tool_registry, SupabaseToolRegistry)
    assert isinstance(runtime._dispatcher._executor, ProviderRoutingExecutor)
    assert isinstance(runtime._dispatcher._executor._adapters["n8n"], N8nAdapter)
    assert isinstance(
        runtime._dispatcher._execution_persistence,
        SupabaseExecutionPersistence,
    )
    assert runtime._dispatcher._executor._adapters["n8n"]._url.endswith(
        "/webhook/dang-tool-execute"
    )


class CustomToolExecutor:
    async def execute(self, payload):
        return None


def test_agent_runtime_factory_adds_api_targets_without_changing_n8n(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv(
        "DANG_N8N_WEBHOOK_URL", "https://n8n.example/webhook/dang-tool-execute"
    )
    monkeypatch.setenv("DANG_N8N_SHARED_SECRET", "x" * 40)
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

    executor = runtime._dispatcher._executor
    assert isinstance(executor, ProviderRoutingExecutor)
    assert isinstance(executor._adapters["n8n"], N8nAdapter)
    assert isinstance(executor._adapters["api"], ApiFunctionExecutor)
    assert set(executor._adapters["api"]._targets) == {
        (UUID("00000000-0000-4000-8000-000000000001"), "inventory-api-v1")
    }
    assert "inventory-secret-value-123" not in repr(
        executor._adapters["api"]._targets[
            (UUID("00000000-0000-4000-8000-000000000001"), "inventory-api-v1")
        ]
    )


def test_agent_runtime_factory_rejects_api_target_with_unknown_secret_reference(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv(
        "DANG_N8N_WEBHOOK_URL", "https://n8n.example/webhook/dang-tool-execute"
    )
    monkeypatch.setenv("DANG_N8N_SHARED_SECRET", "x" * 40)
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


def test_agent_runtime_factory_accepts_custom_registry_and_executor_without_n8n(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.delenv("DANG_N8N_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("DANG_N8N_SHARED_SECRET", raising=False)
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


def test_agent_runtime_factory_registers_explicit_local_tools_without_n8n(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.delenv("DANG_N8N_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("DANG_N8N_SHARED_SECRET", raising=False)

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
    monkeypatch.setenv(
        "DANG_N8N_WEBHOOK_URL", "https://n8n.example/webhook/dang-tool-execute"
    )
    monkeypatch.setenv("DANG_N8N_SHARED_SECRET", "x" * 40)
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
    monkeypatch.setenv(
        "DANG_N8N_WEBHOOK_URL", "https://n8n.example/webhook/dang-tool-execute"
    )
    monkeypatch.setenv("DANG_N8N_SHARED_SECRET", "x" * 40)
    monkeypatch.setenv("DANG_OPERATION_WORKER_ENABLED", "true")
    monkeypatch.setenv("DANG_OPERATION_WORKER_WEBHOOK_KEY", "short")

    with pytest.raises(RuntimeError, match="32-character"):
        build_agent_core_runtime(
            supabase_client=object(),
            knowledge_runtime=KnowledgeRuntimeFake(),
        )


def test_operation_worker_runtime_is_constructed_only_when_explicitly_enabled(monkeypatch) -> None:
    configure_gemini(monkeypatch)
    monkeypatch.setenv(
        "DANG_N8N_WEBHOOK_URL", "https://n8n.example/webhook/dang-tool-execute"
    )
    monkeypatch.setenv("DANG_N8N_SHARED_SECRET", "x" * 40)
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
    monkeypatch.setenv(
        "DANG_N8N_WEBHOOK_URL", "https://n8n.example/webhook/dang-tool-execute"
    )
    monkeypatch.setenv("DANG_N8N_SHARED_SECRET", "x" * 40)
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
    assert isinstance(executor._adapters["n8n"], N8nAdapter)
    assert isinstance(executor._adapters["mcp"], McpFunctionExecutor)
    target = executor._adapters["mcp"]._targets[
        (UUID("00000000-0000-4000-8000-000000000001"), "mcp-inventory-v1")
    ]
    assert target.tool_bindings == {
        "inventory.adjust": "adjust_stock",
        "inventory.read": "read_stock",
    }
    assert "inventory-mcp-secret-value-123" not in repr(target)


def test_agent_runtime_factory_runs_api_without_n8n(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.delenv("DANG_N8N_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("DANG_N8N_SHARED_SECRET", raising=False)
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
    assert "n8n" not in adapters
    assert isinstance(adapters["api"], ApiFunctionExecutor)


def test_agent_runtime_factory_runs_mcp_without_n8n(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.delenv("DANG_N8N_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("DANG_N8N_SHARED_SECRET", raising=False)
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
    assert "n8n" not in adapters
    assert isinstance(adapters["mcp"], McpFunctionExecutor)


def test_agent_runtime_factory_rejects_mcp_secret_outside_managed_namespace(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv(
        "DANG_N8N_WEBHOOK_URL", "https://n8n.example/webhook/dang-tool-execute"
    )
    monkeypatch.setenv("DANG_N8N_SHARED_SECRET", "x" * 40)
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


def test_api_and_mcp_target_builders_use_one_settings_secret_snapshot(monkeypatch):
    configure_gemini(monkeypatch)
    api_definition = [{
        "organization_id": "00000000-0000-4000-8000-000000000001",
        "target_ref": "inventory-api-v1",
        "url": "https://inventory.example.com/v1/tools/execute",
        "allowed_hostname": "inventory.example.com",
        "auth_header_name": "X-API-Key",
        "secret_env": "DANG_API_SECRET_INVENTORY",
    }]
    mcp_definition = [{
        "organization_id": "00000000-0000-4000-8000-000000000001",
        "target_ref": "mcp-inventory-v1",
        "url": "https://mcp.example.com/mcp",
        "allowed_hostname": "mcp.example.com",
        "auth_header_name": "Authorization",
        "secret_env": "DANG_MCP_SECRET_INVENTORY",
        "tool_bindings": {"inventory.read": "read_stock"},
    }]
    monkeypatch.setenv("DANG_API_TARGETS_JSON", json.dumps(api_definition))
    monkeypatch.setenv("DANG_MCP_TARGETS_JSON", json.dumps(mcp_definition))
    monkeypatch.setenv("DANG_API_SECRET_INVENTORY", "api-inventory-secret-value")
    monkeypatch.setenv("DANG_MCP_SECRET_INVENTORY", "mcp-inventory-secret-value")
    from dang.core.config import get_settings

    settings = get_settings()
    monkeypatch.delenv("DANG_API_TARGETS_JSON")
    monkeypatch.delenv("DANG_MCP_TARGETS_JSON")
    monkeypatch.delenv("DANG_API_SECRET_INVENTORY")
    monkeypatch.delenv("DANG_MCP_SECRET_INVENTORY")

    api_targets = build_api_targets_from_environment(settings)
    mcp_targets = build_mcp_targets_from_environment(settings)

    assert len(api_targets) == 1
    assert len(mcp_targets) == 1
    api_target = next(iter(api_targets.values()))
    mcp_target = next(iter(mcp_targets.values()))
    assert api_target.auth_secret == "api-inventory-secret-value"
    assert mcp_target.auth_secret == "mcp-inventory-secret-value"


def test_model_router_uses_injected_settings_snapshot_after_environment_changes(monkeypatch):
    configure_gemini(monkeypatch)
    monkeypatch.setenv("DANG_LLM_GEMINI_INPUT_COST_MICROUSD_PER_1K", "1250")
    monkeypatch.setenv("DANG_LLM_GEMINI_OUTPUT_COST_MICROUSD_PER_1K", "5000")
    settings = get_settings()

    monkeypatch.delenv("DANG_LLM_GEMINI_API_KEY")
    monkeypatch.delenv("DANG_LLM_GEMINI_MODEL")
    monkeypatch.delenv("DANG_LLM_LANGUAGES")
    monkeypatch.delenv("DANG_LLM_GEMINI_INPUT_COST_MICROUSD_PER_1K")
    monkeypatch.delenv("DANG_LLM_GEMINI_OUTPUT_COST_MICROUSD_PER_1K")

    router, policy = build_model_router_from_environment(settings)

    assert set(router._providers) == {"gemini"}
    assert router._providers["gemini"].capabilities.input_cost_microusd_per_1k_tokens == 1250
    assert router._providers["gemini"].capabilities.output_cost_microusd_per_1k_tokens == 5000
    assert policy.allow_cloud is True
