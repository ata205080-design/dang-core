from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from dang.tools.approvals import ApprovalRecord
from dang.tools.adapters.routing import ProviderRoutingExecutor
from dang.tools.contracts import (
    ExecutionStatus,
    RiskLevel,
    ToolDefinition,
    ToolExecutionRequest,
    TrustedExecutionContext,
)
from dang.tools.dispatcher import ToolDispatcher
from dang.core.harness_runtime import ToolExecutionSandbox, ToolSandboxLimits
from dang.tools.adapters.mcp import McpFunctionExecutor
from dang.tools.idempotency import InMemoryIdempotencyStore
from dang.tools.registry import InMemoryToolRegistry
from pydantic import ValidationError


class ApprovalRepo:
    def __init__(self, record=None):
        self.record = record

    async def get_valid(self, approval_id):
        return self.record if self.record and self.record.approval_id == approval_id else None


class AuditWriterFake:
    def __init__(self):
        self.events = []

    async def record(self, event, *, required=False):
        self.events.append((event, required))
        return True


class FakeExecutor:
    def __init__(self):
        self.calls = 0
        self.payloads = []

    async def execute(self, payload):
        self.calls += 1
        self.payloads.append(payload)
        return SimpleNamespace(
            status="succeeded",
            result={"count": 3},
            execution_id="exec-123",
            error_code=None,
            message=None,
        )


@pytest.fixture
def setup():
    org, user = uuid4(), uuid4()
    context = TrustedExecutionContext(
        request_id=uuid4(),
        trace_id=uuid4(),
        organization_id=org,
        user_id=user,
        role="operator",
        permissions={"tool:inventory.read:execute"},
    )
    tool = ToolDefinition(
        tool_id="inventory.read",
        version="1.0.0",
        description="Read inventory",
        organization_id=org,
        allowed_roles={"operator"},
        risk_level=RiskLevel.LOW,
        execution_target_ref="local.inventory.read",
        input_schema={
            "type": "object",
            "properties": {"warehouse_id": {"type": "string"}},
            "required": ["warehouse_id"],
            "additionalProperties": False,
        },
    )
    executor = FakeExecutor()
    dispatcher = ToolDispatcher(
        registry=InMemoryToolRegistry([tool]),
        idempotency=InMemoryIdempotencyStore(),
        approvals=ApprovalRepo(),
        executor=executor,
    )
    request = ToolExecutionRequest(
        tool_id="inventory.read",
        tool_version="1.0.0",
        arguments={"warehouse_id": "WH-1"},
        idempotency_key="idempotency-key-0001",
    )
    return context, dispatcher, request, executor


@pytest.mark.asyncio
async def test_dispatch_executes_and_returns_executor_result(setup):
    context, dispatcher, request, executor = setup
    result = await dispatcher.dispatch(request, context)
    assert result.status == ExecutionStatus.SUCCEEDED
    assert result.result == {"count": 3}
    assert executor.calls == 1


@pytest.mark.asyncio
async def test_dispatch_supports_custom_tool_with_provider_target():
    organization_id, user_id = uuid4(), uuid4()
    context = TrustedExecutionContext(
        request_id=uuid4(),
        trace_id=uuid4(),
        organization_id=organization_id,
        user_id=user_id,
        role="operator",
        permissions={"tool:inventory.read:execute"},
    )
    tool = ToolDefinition(
        tool_id="inventory.read",
        version="1.0.0",
        description="Read inventory using a custom executor",
        organization_id=organization_id,
        allowed_roles={"operator"},
        risk_level=RiskLevel.LOW,
        execution_provider="local",
        execution_target_ref="local.inventory",
        input_schema={"type": "object", "additionalProperties": False},
    )
    executor = FakeExecutor()
    dispatcher = ToolDispatcher(
        registry=InMemoryToolRegistry([tool]),
        idempotency=InMemoryIdempotencyStore(),
        approvals=ApprovalRepo(),
        executor=executor,
    )
    request = ToolExecutionRequest(
        tool_id="inventory.read",
        tool_version="1.0.0",
        arguments={},
        idempotency_key="custom-executor-tool-0001",
    )

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.SUCCEEDED
    assert executor.payloads[0]["contract_version"] == "1.2"
    assert executor.payloads[0]["tool"]["execution_provider"] == "local"
    assert executor.payloads[0]["tool"]["execution_target_ref"] == "local.inventory"


@pytest.mark.asyncio
async def test_dispatcher_routes_tool_to_declared_provider():
    organization_id, user_id = uuid4(), uuid4()
    context = TrustedExecutionContext(
        request_id=uuid4(),
        trace_id=uuid4(),
        organization_id=organization_id,
        user_id=user_id,
        role="operator",
        permissions={"tool:inventory.read:execute"},
    )
    tool = ToolDefinition(
        tool_id="inventory.read",
        version="1.0.0",
        description="Read inventory through API",
        organization_id=organization_id,
        allowed_roles={"operator"},
        risk_level=RiskLevel.LOW,
        execution_provider="api",
        execution_target_ref="inventory-api-v1",
        input_schema={"type": "object", "additionalProperties": False},
    )
    local_executor = FakeExecutor()
    api_executor = FakeExecutor()
    router = ProviderRoutingExecutor(
        {"local": local_executor, "api": api_executor}
    )
    dispatcher = ToolDispatcher(
        registry=InMemoryToolRegistry([tool]),
        idempotency=InMemoryIdempotencyStore(),
        approvals=ApprovalRepo(),
        executor=router,
    )
    request = ToolExecutionRequest(
        tool_id="inventory.read",
        tool_version="1.0.0",
        arguments={},
        idempotency_key="provider-router-dispatch-001",
    )

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.SUCCEEDED
    assert api_executor.calls == 1
    assert local_executor.calls == 0
    assert api_executor.payloads[0]["contract_version"] == "1.2"
    assert api_executor.payloads[0]["tool"]["execution_provider"] == "api"
    assert api_executor.payloads[0]["tool"]["execution_target_ref"] == "inventory-api-v1"


@pytest.mark.asyncio
async def test_duplicate_request_does_not_execute_twice(setup):
    context, dispatcher, request, executor = setup
    first = await dispatcher.dispatch(request, context)
    second = await dispatcher.dispatch(request, context)
    assert first.status == second.status == ExecutionStatus.SUCCEEDED
    assert executor.calls == 1


@pytest.mark.asyncio
async def test_missing_permission_is_rejected(setup):
    context, dispatcher, request, _ = setup
    context = context.model_copy(update={"permissions": set()})
    result = await dispatcher.dispatch(request, context)
    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "POLICY_DENIED"


@pytest.mark.asyncio
async def test_idempotency_key_cannot_be_reused_for_different_payload(setup):
    context, dispatcher, request, executor = setup
    await dispatcher.dispatch(request, context)
    changed = request.model_copy(update={"arguments": {"warehouse_id": "WH-2"}})
    result = await dispatcher.dispatch(changed, context)
    assert result.error_code == "IDEMPOTENCY_CONFLICT"
    assert executor.calls == 1


@pytest.mark.asyncio
async def test_high_risk_tool_cannot_skip_approval(setup):
    context, dispatcher, request, _ = setup
    tool = ToolDefinition(
        tool_id="inventory.delete",
        version="1.0.0",
        description="Delete inventory",
        organization_id=context.organization_id,
        allowed_roles={"operator"},
        risk_level=RiskLevel.HIGH,
        approval_required=False,
        execution_target_ref="local.inventory.delete",
        input_schema={"type": "object", "additionalProperties": False},
    )
    dispatcher._registry = InMemoryToolRegistry([tool])
    request = request.model_copy(update={"tool_id": "inventory.delete", "arguments": {}})
    result = await dispatcher.dispatch(request, context)
    assert result.error_code == "POLICY_DENIED"


@pytest.mark.asyncio
async def test_approval_must_match_request_and_be_from_another_user(setup):
    context, dispatcher, request, _ = setup
    tool = ToolDefinition(
        tool_id="inventory.read",
        version="1.0.0",
        description="Read inventory",
        organization_id=context.organization_id,
        allowed_roles={"operator"},
        risk_level=RiskLevel.MEDIUM,
        approval_required=True,
        execution_target_ref="local.inventory.read",
        input_schema={
            "type": "object",
            "properties": {"warehouse_id": {"type": "string"}},
            "required": ["warehouse_id"],
            "additionalProperties": False,
        },
    )
    dispatcher._registry = InMemoryToolRegistry([tool])
    approval = ApprovalRecord(
        approval_id=uuid4(),
        organization_id=context.organization_id,
        request_id=uuid4(),
        requester_id=context.user_id,
        approver_id=context.user_id,
        payload_fingerprint="wrong",
        tool_id=tool.tool_id,
        tool_version=tool.version,
        approved=True,
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    dispatcher._approvals = ApprovalRepo(approval)
    request = request.model_copy(update={"approval_id": approval.approval_id})
    result = await dispatcher.dispatch(request, context)
    assert result.status == ExecutionStatus.AWAITING_APPROVAL


def test_tool_input_schema_must_reject_unknown_properties():
    with pytest.raises(ValidationError):
        ToolDefinition(
            tool_id="inventory.read",
            version="1.0.0",
            description="Read inventory",
            allowed_roles={"operator"},
            risk_level=RiskLevel.LOW,
            execution_target_ref="local.inventory.read",
            input_schema={"type": "object"},
        )


@pytest.mark.asyncio
async def test_dispatch_rejects_executor_result_outside_output_schema(setup):
    context, dispatcher, request, executor = setup
    tool = await dispatcher._registry.get(context.organization_id, request.tool_id)
    tool = tool.model_copy(
        update={
            "output_schema": {
                "type": "object",
                "properties": {"count": {"type": "integer"}},
                "additionalProperties": False,
            }
        }
    )
    dispatcher._registry = InMemoryToolRegistry([tool])

    async def invalid_execute(payload):
        return SimpleNamespace(
            status="succeeded",
            result={"count": 3, "unexpected": True},
            execution_id="exec-invalid-output",
            error_code=None,
            message=None,
        )

    executor.execute = invalid_execute
    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.ACCEPTED
    assert result.error_code == "EXECUTOR_OUTCOME_UNKNOWN"
    assert result.result is None


@pytest.mark.asyncio
async def test_in_memory_executor_timeout_is_non_terminal_and_replayed_as_accepted(setup):
    context, dispatcher, request, executor = setup

    async def timeout_execute(payload):
        executor.calls += 1
        raise httpx.ReadTimeout("provider response timed out")

    executor.execute = timeout_execute

    first = await dispatcher.dispatch(request, context)
    second = await dispatcher.dispatch(request, context)

    assert first.status == ExecutionStatus.ACCEPTED
    assert first.error_code == "EXECUTOR_OUTCOME_UNKNOWN"
    assert second.status == ExecutionStatus.ACCEPTED
    assert second.error_code == "EXECUTOR_OUTCOME_UNKNOWN"
    assert executor.calls == 1


@pytest.mark.asyncio
async def test_in_memory_replay_is_checked_against_output_schema(setup):
    import hashlib
    import json

    from dang.tools.idempotency import IdempotencyRecord

    context, dispatcher, request, executor = setup
    tool = await dispatcher._registry.get(context.organization_id, request.tool_id)
    tool = tool.model_copy(
        update={
            "output_schema": {
                "type": "object",
                "properties": {"count": {"type": "integer"}},
                "additionalProperties": False,
            }
        }
    )
    dispatcher._registry = InMemoryToolRegistry([tool])
    canonical = json.dumps(
        {
            "tool_id": tool.tool_id,
            "version": tool.version,
            "execution_provider": tool.execution_provider,
            "execution_target_ref": tool.execution_target_ref,
            "organization_id": str(context.organization_id),
            "actor_user_id": str(context.user_id),
            "arguments": request.arguments,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    fingerprint = hashlib.sha256(canonical.encode()).hexdigest()
    dispatcher._idempotency._records[request.idempotency_key] = IdempotencyRecord(
        fingerprint=fingerprint,
        status="completed",
        response={
            "request_id": str(context.request_id),
            "status": "succeeded",
            "result": {"count": "not-an-integer"},
        },
    )

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.FAILED
    assert result.error_code == "IDEMPOTENCY_REPLAY_INVALID"
    assert result.result is None
    assert executor.calls == 0



@pytest.mark.asyncio
async def test_dispatcher_emits_mcp_v12_contract_accepted_by_adapter():
    organization_id, user_id = uuid4(), uuid4()
    context = TrustedExecutionContext(
        request_id=uuid4(),
        trace_id=uuid4(),
        organization_id=organization_id,
        user_id=user_id,
        role="operator",
        permissions={"tool:inventory.read:execute"},
    )
    tool = ToolDefinition(
        tool_id="inventory.read",
        version="1.0.0",
        description="Read inventory through MCP",
        organization_id=organization_id,
        allowed_roles={"operator"},
        risk_level=RiskLevel.LOW,
        execution_provider="mcp",
        execution_target_ref="inventory.server",
        input_schema={"type": "object", "additionalProperties": False},
    )
    executor = FakeExecutor()
    dispatcher = ToolDispatcher(
        registry=InMemoryToolRegistry([tool]),
        idempotency=InMemoryIdempotencyStore(),
        approvals=ApprovalRepo(),
        executor=executor,
    )
    request = ToolExecutionRequest(
        tool_id="inventory.read",
        tool_version="1.0.0",
        arguments={},
        idempotency_key="mcp-contract-version-0001",
    )

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.SUCCEEDED
    payload = executor.payloads[0]
    assert payload["contract_version"] == "1.2"
    parsed = McpFunctionExecutor._parse_payload(payload)
    assert parsed[0] == organization_id
    assert parsed[1] == "inventory.server"
    assert parsed[2] == "inventory.read"


@pytest.mark.asyncio
async def test_dispatcher_enforces_harness_sandbox_provider_allowlist(setup):
    context, dispatcher, request, executor = setup
    dispatcher._sandbox = ToolExecutionSandbox(
        ToolSandboxLimits(allowed_providers=frozenset({"api"}))
    )

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "SANDBOX_REQUEST_REJECTED"
    assert executor.calls == 0

    dispatcher._sandbox = ToolExecutionSandbox()
    retried = await dispatcher.dispatch(request, context)
    assert retried.status == ExecutionStatus.SUCCEEDED
    assert executor.calls == 1


@pytest.mark.asyncio
async def test_durable_acceptance_enforces_sandbox_before_ledger_write(setup):
    context, dispatcher, request, executor = setup
    dispatcher._sandbox = ToolExecutionSandbox(
        ToolSandboxLimits(allowed_providers=frozenset({"api"}))
    )

    class Ledger:
        def __init__(self):
            self.calls = 0

        async def accept(self, **kwargs):
            self.calls += 1
            raise AssertionError("sandbox rejection must happen before ledger write")

    ledger = Ledger()
    result = await dispatcher.accept_operation(request, context, ledger=ledger)

    assert result.status == ExecutionStatus.REJECTED
    assert result.error_code == "SANDBOX_REQUEST_REJECTED"
    assert ledger.calls == 0
    assert executor.calls == 0



@pytest.mark.asyncio
async def test_dispatch_writes_bounded_success_audit_event(setup):
    context, dispatcher, request, _ = setup
    audit_writer = AuditWriterFake()
    dispatcher._audit_writer = audit_writer

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.SUCCEEDED
    assert len(audit_writer.events) == 1
    event, required = audit_writer.events[0]
    assert event.event_type == "tool.dispatch.completed"
    assert event.outcome == "success"
    assert event.organization_id == context.organization_id
    assert event.actor_user_id == context.user_id
    assert event.target_type == "tool"
    assert event.target_id == request.tool_id
    assert event.details == {
        "request_id": str(context.request_id),
        "tool_name": request.tool_id,
        "status": "succeeded",
    }
    assert required is False


@pytest.mark.asyncio
async def test_dispatch_writes_denied_audit_event_without_arguments(setup):
    context, dispatcher, request, _ = setup
    audit_writer = AuditWriterFake()
    dispatcher._audit_writer = audit_writer
    denied_context = context.model_copy(update={"permissions": set()})

    result = await dispatcher.dispatch(request, denied_context)

    assert result.status == ExecutionStatus.REJECTED
    event, required = audit_writer.events[0]
    assert event.event_type == "tool.dispatch.denied"
    assert event.outcome == "denied"
    assert event.details["error_code"] == "POLICY_DENIED"
    assert "arguments" not in event.details
    assert required is False



@pytest.mark.asyncio
async def test_dispatch_does_not_audit_awaiting_approval_as_completed(setup):
    context, dispatcher, request, _ = setup
    audit_writer = AuditWriterFake()
    dispatcher._audit_writer = audit_writer
    tool = ToolDefinition(
        tool_id="inventory.read",
        version="1.0.0",
        description="Read inventory",
        organization_id=context.organization_id,
        allowed_roles={"operator"},
        risk_level=RiskLevel.MEDIUM,
        approval_required=True,
        execution_target_ref="local.inventory.read",
        input_schema={
            "type": "object",
            "properties": {"warehouse_id": {"type": "string"}},
            "required": ["warehouse_id"],
            "additionalProperties": False,
        },
    )
    dispatcher._registry = InMemoryToolRegistry([tool])

    class ApprovalPersistence:
        async def get_approval(self, **kwargs):
            return None

        async def create_approval_request(self, **kwargs):
            return uuid4()

    dispatcher._execution_persistence = ApprovalPersistence()

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.AWAITING_APPROVAL
    assert audit_writer.events == []
