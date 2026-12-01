from dataclasses import replace
from uuid import uuid4

import pytest

from dang.integrations.supabase_identity import (
    AuthenticatedOrganizationUser,
    IdentityAuthorizationError,
    IdentityProviderUnavailableError,
)
from dang.tools.contracts import (
    ExecutionStatus,
    RiskLevel,
    ToolDefinition,
    ToolExecutionResult,
)
from dang.tools.operation_handler import SupabaseToolOperationHandler
from dang.tools.operation_ledger import OperationClaimOutcome, OperationLease


class IdentityFake:
    def __init__(self, identity=None, error=None):
        self.identity = identity
        self.error = error
        self.calls = []

    async def resolve_active_membership(self, *, organization_id, user_id):
        self.calls.append((organization_id, user_id))
        if self.error:
            raise self.error
        return self.identity


class RegistryFake:
    def __init__(self, tool):
        self.tool = tool
        self.calls = []

    async def get(self, organization_id, tool_id):
        self.calls.append((organization_id, tool_id))
        return self.tool


class DispatcherFake:
    def __init__(self, result):
        self.result = result
        self.calls = []

    async def dispatch(self, request, context):
        self.calls.append((request, context))
        return self.result


def make_tool(*, organization_id=None, allowed_roles=None):
    return ToolDefinition(
        tool_id="inventory.adjust",
        version="2.1.0",
        description="Adjust inventory",
        organization_id=organization_id or uuid4(),
        enabled=True,
        allowed_roles=allowed_roles or {"operator", "manager"},
        risk_level=RiskLevel.LOW,
        workflow_id="workflow-inventory-adjust",
        input_schema={
            "type": "object",
            "properties": {"sku": {"type": "string"}},
            "required": ["sku"],
            "additionalProperties": False,
        },
    )


def make_operation(*, payload=None, idempotency_key="operation-idempotency-001"):
    organization_id, actor_user_id = uuid4(), uuid4()
    operation_id = uuid4()
    request_id, trace_id = uuid4(), uuid4()
    accepted_payload = payload or {
        "contract_version": "1.1",
        "request_id": str(request_id),
        "trace_id": str(trace_id),
        "tool": {
            "tool_id": "inventory.adjust",
            "version": "2.1.0",
            "execution_provider": "local",
            "workflow_id": "workflow-inventory-adjust",
        },
        "input": {"sku": "SKU-1"},
        "execution": {
            "idempotency_key": idempotency_key,
            "approval_id": None,
        },
    }
    operation = OperationLease(
        outcome=OperationClaimOutcome.ACQUIRED,
        operation_id=operation_id,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        operation_type=SupabaseToolOperationHandler.OPERATION_TYPE,
        idempotency_key=idempotency_key,
        status="running",
        lease_token=uuid4(),
        lease_generation=1,
        lease_worker_id="worker-1",
        payload=accepted_payload,
    )
    return operation, request_id, trace_id


@pytest.mark.asyncio
async def test_handler_rebuilds_trusted_context_from_ledger_and_live_membership():
    operation, request_id, trace_id = make_operation()
    identity = AuthenticatedOrganizationUser(
        user_id=operation.actor_user_id,
        organization_id=operation.organization_id,
        role="operator",
    )
    identity_provider = IdentityFake(identity=identity)
    registry = RegistryFake(make_tool(organization_id=operation.organization_id))
    dispatcher = DispatcherFake(ToolExecutionResult(
        request_id=request_id,
        status=ExecutionStatus.SUCCEEDED,
        result={"updated": 1},
    ))
    handler = SupabaseToolOperationHandler(
        identity_provider=identity_provider,
        registry=registry,
        dispatcher=dispatcher,
    )

    result = await handler.execute(operation)

    assert result.status == "succeeded"
    assert result.result == {"updated": 1}
    assert identity_provider.calls == [(operation.organization_id, operation.actor_user_id)]
    request, context = dispatcher.calls[0]
    assert request.tool_id == "inventory.adjust"
    assert request.tool_version == "2.1.0"
    assert request.arguments == {"sku": "SKU-1"}
    assert context.organization_id == operation.organization_id
    assert context.user_id == operation.actor_user_id
    assert context.role == "operator"
    assert context.request_id == request_id
    assert context.trace_id == trace_id
    assert context.permissions == {"tool:inventory.adjust:execute"}


@pytest.mark.asyncio
async def test_handler_rejects_when_execution_target_changed_after_acceptance():
    operation, _, _ = make_operation()
    identity = AuthenticatedOrganizationUser(
        user_id=operation.actor_user_id,
        organization_id=operation.organization_id,
        role="operator",
    )
    changed_tool = make_tool(organization_id=operation.organization_id)
    changed_tool = changed_tool.model_copy(update={"workflow_id": "workflow-replaced"})
    dispatcher = DispatcherFake(None)
    handler = SupabaseToolOperationHandler(
        identity_provider=IdentityFake(identity=identity),
        registry=RegistryFake(changed_tool),
        dispatcher=dispatcher,
    )

    result = await handler.execute(operation)

    assert result.status == "final_failure"
    assert result.error_code == "TOOL_EXECUTION_TARGET_CHANGED"
    assert dispatcher.calls == []




@pytest.mark.asyncio
async def test_handler_rejects_provider_target_ref_changed_after_acceptance():
    operation, _, _ = make_operation()
    payload = {
        **operation.payload,
        "contract_version": "1.2",
        "tool": {
            "tool_id": "inventory.adjust",
            "version": "2.1.0",
            "execution_provider": "api",
            "workflow_id": None,
            "execution_target_ref": "inventory-api-v1",
        },
    }
    operation = replace(operation, payload=payload)
    identity = AuthenticatedOrganizationUser(
        user_id=operation.actor_user_id,
        organization_id=operation.organization_id,
        role="operator",
    )
    changed_tool = make_tool(organization_id=operation.organization_id).model_copy(
        update={
            "execution_provider": "api",
            "workflow_id": None,
            "execution_target_ref": "inventory-api-v2",
        }
    )
    dispatcher = DispatcherFake(None)
    handler = SupabaseToolOperationHandler(
        identity_provider=IdentityFake(identity=identity),
        registry=RegistryFake(changed_tool),
        dispatcher=dispatcher,
    )

    result = await handler.execute(operation)

    assert result.status == "final_failure"
    assert result.error_code == "TOOL_EXECUTION_TARGET_CHANGED"
    assert dispatcher.calls == []


@pytest.mark.asyncio
async def test_handler_accepts_matching_provider_target_ref():
    operation, request_id, _ = make_operation()
    operation = replace(
        operation,
        payload={
            **operation.payload,
            "contract_version": "1.2",
            "tool": {
                "tool_id": "inventory.adjust",
                "version": "2.1.0",
                "execution_provider": "api",
                "workflow_id": None,
                "execution_target_ref": "inventory-api-v1",
            },
        },
    )
    identity = AuthenticatedOrganizationUser(
        user_id=operation.actor_user_id,
        organization_id=operation.organization_id,
        role="operator",
    )
    matching_tool = make_tool(organization_id=operation.organization_id).model_copy(
        update={
            "execution_provider": "api",
            "workflow_id": None,
            "execution_target_ref": "inventory-api-v1",
        }
    )
    dispatcher = DispatcherFake(
        ToolExecutionResult(
            request_id=request_id,
            status=ExecutionStatus.SUCCEEDED,
            result={"updated": 1},
        )
    )
    handler = SupabaseToolOperationHandler(
        identity_provider=IdentityFake(identity=identity),
        registry=RegistryFake(matching_tool),
        dispatcher=dispatcher,
    )

    result = await handler.execute(operation)

    assert result.status == "succeeded"
    assert len(dispatcher.calls) == 1


@pytest.mark.asyncio
async def test_handler_marks_unconfigured_provider_as_definitive_failure():
    operation, request_id, _ = make_operation()
    operation = replace(
        operation,
        payload={
            **operation.payload,
            "contract_version": "1.2",
            "tool": {
                "tool_id": "inventory.adjust",
                "version": "2.1.0",
                "execution_provider": "mcp",
                "workflow_id": None,
                "execution_target_ref": "mcp-inventory-v1",
            },
        },
    )
    identity = AuthenticatedOrganizationUser(
        user_id=operation.actor_user_id,
        organization_id=operation.organization_id,
        role="operator",
    )
    matching_tool = make_tool(organization_id=operation.organization_id).model_copy(
        update={
            "execution_provider": "mcp",
            "workflow_id": None,
            "execution_target_ref": "mcp-inventory-v1",
        }
    )
    dispatcher = DispatcherFake(
        ToolExecutionResult(
            request_id=request_id,
            status=ExecutionStatus.FAILED,
            error_code="PROVIDER_NOT_CONFIGURED",
        )
    )
    handler = SupabaseToolOperationHandler(
        identity_provider=IdentityFake(identity=identity),
        registry=RegistryFake(matching_tool),
        dispatcher=dispatcher,
    )

    result = await handler.execute(operation)

    assert result.status == "final_failure"
    assert result.error_code == "PROVIDER_NOT_CONFIGURED"


@pytest.mark.asyncio
async def test_handler_keeps_legacy_v1_payloads_executable():
    operation, request_id, _ = make_operation()
    legacy_payload = {
        **operation.payload,
        "contract_version": "1.0",
        "tool": {
            "tool_id": "inventory.adjust",
            "version": "2.1.0",
        },
    }
    operation = replace(operation, payload=legacy_payload)
    identity = AuthenticatedOrganizationUser(
        user_id=operation.actor_user_id,
        organization_id=operation.organization_id,
        role="operator",
    )
    dispatcher = DispatcherFake(
        ToolExecutionResult(
            request_id=request_id,
            status=ExecutionStatus.SUCCEEDED,
            result={"updated": 1},
        )
    )
    handler = SupabaseToolOperationHandler(
        identity_provider=IdentityFake(identity=identity),
        registry=RegistryFake(make_tool(organization_id=operation.organization_id)),
        dispatcher=dispatcher,
    )

    result = await handler.execute(operation)

    assert result.status == "succeeded"
    assert len(dispatcher.calls) == 1


@pytest.mark.asyncio
async def test_handler_rejects_payload_idempotency_key_mismatch_with_ledger():
    operation, _, _ = make_operation(
        idempotency_key="ledger-idempotency-key-001"
    )
    operation = replace(
        operation,
        payload={
            **operation.payload,
            "execution": {
                "idempotency_key": "different-idempotency-key-001",
                "approval_id": None,
            },
        },
    )
    identity_provider = IdentityFake()
    dispatcher = DispatcherFake(None)
    handler = SupabaseToolOperationHandler(
        identity_provider=identity_provider,
        registry=RegistryFake(make_tool(organization_id=operation.organization_id)),
        dispatcher=dispatcher,
    )

    result = await handler.execute(operation)

    assert result.status == "final_failure"
    assert result.error_code == "OPERATION_IDEMPOTENCY_KEY_MISMATCH"
    assert identity_provider.calls == []
    assert dispatcher.calls == []


@pytest.mark.asyncio
async def test_handler_never_trusts_role_claims_from_operation_payload():
    operation, _, _ = make_operation()
    operation = replace(
        operation, payload={**operation.payload, "role": "owner"}
    )
    dispatcher = DispatcherFake(None)
    handler = SupabaseToolOperationHandler(
        identity_provider=IdentityFake(),
        registry=RegistryFake(make_tool()),
        dispatcher=dispatcher,
    )

    result = await handler.execute(operation)

    assert result.status == "final_failure"
    assert result.error_code == "OPERATION_PAYLOAD_INVALID"
    assert dispatcher.calls == []


@pytest.mark.asyncio
async def test_handler_rejects_actor_without_active_membership():
    operation, _, _ = make_operation()
    dispatcher = DispatcherFake(None)
    handler = SupabaseToolOperationHandler(
        identity_provider=IdentityFake(error=IdentityAuthorizationError("inactive")),
        registry=RegistryFake(make_tool()),
        dispatcher=dispatcher,
    )

    result = await handler.execute(operation)

    assert result.status == "final_failure"
    assert result.error_code == "ACTOR_MEMBERSHIP_INACTIVE"
    assert dispatcher.calls == []


@pytest.mark.asyncio
async def test_handler_retries_when_membership_provider_is_unavailable():
    operation, _, _ = make_operation()
    dispatcher = DispatcherFake(None)
    handler = SupabaseToolOperationHandler(
        identity_provider=IdentityFake(error=IdentityProviderUnavailableError("offline")),
        registry=RegistryFake(make_tool()),
        dispatcher=dispatcher,
    )

    result = await handler.execute(operation)

    assert result.status == "retryable_failure"
    assert result.error_code == "IDENTITY_PROVIDER_UNAVAILABLE"
    assert dispatcher.calls == []


@pytest.mark.asyncio
async def test_handler_quarantines_ambiguous_dispatch_failure():
    operation, request_id, _ = make_operation()
    identity = AuthenticatedOrganizationUser(
        user_id=operation.actor_user_id,
        organization_id=operation.organization_id,
        role="operator",
    )
    dispatcher = DispatcherFake(ToolExecutionResult(
        request_id=request_id,
        status=ExecutionStatus.FAILED,
        error_code="EXECUTOR_FAILURE",
    ))
    handler = SupabaseToolOperationHandler(
        identity_provider=IdentityFake(identity=identity),
        registry=RegistryFake(make_tool()),
        dispatcher=dispatcher,
    )

    result = await handler.execute(operation)

    assert result.status == "unknown_outcome"
    assert result.error_code == "EXECUTOR_FAILURE"


@pytest.mark.asyncio
async def test_handler_fails_closed_when_tool_is_missing_or_disabled():
    operation, _, _ = make_operation()
    identity = AuthenticatedOrganizationUser(
        user_id=operation.actor_user_id,
        organization_id=operation.organization_id,
        role="operator",
    )
    dispatcher = DispatcherFake(None)
    handler = SupabaseToolOperationHandler(
        identity_provider=IdentityFake(identity=identity),
        registry=RegistryFake(None),
        dispatcher=dispatcher,
    )

    result = await handler.execute(operation)

    assert result.status == "final_failure"
    assert result.error_code == "TOOL_NOT_FOUND_OR_DISABLED"
    assert dispatcher.calls == []


@pytest.mark.asyncio
async def test_handler_preserves_provider_execution_id_for_accepted_external_work():
    operation, request_id, _ = make_operation()
    identity = AuthenticatedOrganizationUser(
        user_id=operation.actor_user_id,
        organization_id=operation.organization_id,
        role="operator",
    )
    dispatcher = DispatcherFake(ToolExecutionResult(
        request_id=request_id,
        status=ExecutionStatus.ACCEPTED,
        workflow_execution_id="provider-execution-42",
    ))
    handler = SupabaseToolOperationHandler(
        identity_provider=IdentityFake(identity=identity),
        registry=RegistryFake(make_tool(organization_id=operation.organization_id)),
        dispatcher=dispatcher,
    )

    result = await handler.execute(operation)

    assert result.status == "unknown_outcome"
    assert result.error_code == "TOOL_EXECUTION_ACCEPTED_PENDING_RECONCILIATION"
    assert result.result == {"workflow_execution_id": "provider-execution-42"}
