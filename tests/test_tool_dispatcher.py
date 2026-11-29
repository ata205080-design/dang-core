from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from dang.tools.approvals import ApprovalRecord
from dang.tools.contracts import (
    ExecutionStatus,
    RiskLevel,
    ToolDefinition,
    ToolExecutionRequest,
    TrustedExecutionContext,
)
from dang.tools.dispatcher import ToolDispatcher
from dang.tools.idempotency import InMemoryIdempotencyStore
from dang.tools.registry import InMemoryToolRegistry
from pydantic import ValidationError


class ApprovalRepo:
    def __init__(self, record=None):
        self.record = record

    async def get_valid(self, approval_id):
        return self.record if self.record and self.record.approval_id == approval_id else None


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
        workflow_id="wf-inventory-read",
        registry_record_id=uuid4(),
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
    sent = executor.payloads[0]
    assert sent["actor"] == {
        "user_id": str(context.user_id),
        "role": context.role,
        "verified": True,
        "tenant_id": str(context.organization_id),
    }
    assert sent["registry_resolution"] == {
        "verified": True,
        "source": "trusted_core_registry",
        "organization_id": str(context.organization_id),
        "tool_id": "inventory.read",
        "tool_version": "1.0.0",
        "workflow_id": "wf-inventory-read",
        "enabled": True,
        "approved": True,
        "registry_record_id": str(
            (await dispatcher._registry.get(context.organization_id, "inventory.read")).registry_record_id
        ),
    }


@pytest.mark.asyncio
async def test_idempotency_replay_uses_current_request_id(setup):
    context, dispatcher, request, executor = setup
    first = await dispatcher.dispatch(request, context)
    retry_context = context.model_copy(update={"request_id": uuid4()})

    replay = await dispatcher.dispatch(request, retry_context)

    assert first.status == ExecutionStatus.SUCCEEDED
    assert replay.status == ExecutionStatus.SUCCEEDED
    assert replay.request_id == retry_context.request_id
    assert executor.calls == 1


@pytest.mark.asyncio
async def test_duplicate_request_does_not_execute_twice(setup):
    context, dispatcher, request, executor = setup
    first = await dispatcher.dispatch(request, context)
    second = await dispatcher.dispatch(request, context)
    assert first.status == second.status == ExecutionStatus.SUCCEEDED
    assert executor.calls == 1


@pytest.mark.asyncio
async def test_idempotency_key_is_bound_to_authenticated_actor(setup):
    context, dispatcher, request, executor = setup
    first = await dispatcher.dispatch(request, context)
    other_actor = context.model_copy(update={"user_id": uuid4()})

    replay = await dispatcher.dispatch(request, other_actor)

    assert first.status == ExecutionStatus.SUCCEEDED
    assert replay.status == ExecutionStatus.REJECTED
    assert replay.error_code == "IDEMPOTENCY_CONFLICT"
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
        workflow_id="wf-delete",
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
        workflow_id="wf-read",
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
            workflow_id="wf-read",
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

    assert result.status == ExecutionStatus.FAILED
    assert result.error_code == "EXECUTOR_FAILURE"
    assert result.result is None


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
async def test_dispatch_passes_registry_timeout_to_timeout_aware_executor(setup):
    context, dispatcher, request, _ = setup
    tool = await dispatcher._registry.get(context.organization_id, request.tool_id)
    dispatcher._registry = InMemoryToolRegistry(
        [tool.model_copy(update={"timeout_seconds": 47})]
    )
    observed = {}

    class TimeoutAwareExecutor:
        async def execute(self, payload):
            raise AssertionError("timeout-aware execution path should be used")

        async def execute_with_timeout(self, payload, *, timeout_seconds):
            observed["timeout_seconds"] = timeout_seconds
            return SimpleNamespace(
                status="succeeded",
                result={"count": 3},
                execution_id="exec-timeout-aware",
                error_code=None,
                message=None,
            )

    dispatcher._executor = TimeoutAwareExecutor()
    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.SUCCEEDED
    assert observed["timeout_seconds"] == 47


@pytest.mark.asyncio
async def test_durable_dispatch_persists_accepted_execution_without_terminal_completion(setup):
    from types import SimpleNamespace
    from uuid import uuid4

    from dang.tools.supabase_execution_persistence import ReservationOutcome

    context, dispatcher, request, _ = setup
    lease_token = uuid4()

    class DurablePersistence:
        def __init__(self):
            self.accepted = []
            self.completed = []

        async def reserve_idempotency(self, **kwargs):
            return SimpleNamespace(
                outcome=ReservationOutcome.ACQUIRED,
                lease_token=lease_token,
                response=None,
            )

        async def renew_idempotency_lease(self, **kwargs):
            return True

        async def mark_idempotency_accepted(self, **kwargs):
            self.accepted.append(kwargs)
            return True

        async def complete_idempotency(self, **kwargs):
            self.completed.append(kwargs)
            return True

    persistence = DurablePersistence()
    dispatcher._execution_persistence = persistence

    class AcceptedExecutor:
        async def execute(self, payload):
            return SimpleNamespace(
                status="accepted",
                result=None,
                execution_id="n8n-execution-accepted-42",
                error_code=None,
                message="Workflow accepted",
            )

    dispatcher._executor = AcceptedExecutor()
    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.ACCEPTED
    assert result.workflow_execution_id == "n8n-execution-accepted-42"
    assert len(persistence.accepted) == 1
    assert persistence.accepted[0]["lease_token"] == lease_token
    assert persistence.accepted[0]["response"]["status"] == "accepted"
    assert persistence.completed == []


@pytest.mark.asyncio
async def test_durable_dispatch_renews_idempotency_lease_during_long_execution(
    setup, monkeypatch
):
    import asyncio
    from types import SimpleNamespace
    from uuid import uuid4

    import dang.tools.dispatcher as dispatcher_module
    from dang.tools.supabase_execution_persistence import ReservationOutcome

    context, dispatcher, request, _ = setup
    lease_token = uuid4()
    started = asyncio.Event()
    renewed = asyncio.Event()
    operation_finished = asyncio.Event()
    real_sleep = asyncio.sleep

    async def immediate_heartbeat_sleep(_seconds):
        await started.wait()

    monkeypatch.setattr(dispatcher_module.asyncio, "sleep", immediate_heartbeat_sleep)

    class DurablePersistence:
        def __init__(self):
            self.renewals = []

        async def reserve_idempotency(self, **kwargs):
            return SimpleNamespace(
                outcome=ReservationOutcome.ACQUIRED,
                lease_token=lease_token,
                response=None,
            )

        async def renew_idempotency_lease(self, **kwargs):
            self.renewals.append(kwargs)
            renewed.set()
            await operation_finished.wait()
            await real_sleep(0)
            return True

        async def complete_idempotency(self, **kwargs):
            return True

    class SlowExecutor:
        async def execute_with_timeout(self, payload, *, timeout_seconds):
            started.set()
            await renewed.wait()
            operation_finished.set()
            return SimpleNamespace(
                status="succeeded",
                result={"count": 3},
                execution_id="exec-long-running",
                error_code=None,
                message=None,
            )

    persistence = DurablePersistence()
    dispatcher._execution_persistence = persistence
    dispatcher._executor = SlowExecutor()

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.SUCCEEDED
    assert len(persistence.renewals) == 1
    assert persistence.renewals[0]["lease_token"] == lease_token
    assert persistence.renewals[0]["lease_seconds"] == 120


@pytest.mark.asyncio
async def test_durable_dispatch_reuses_persisted_accepted_execution(setup):
    from types import SimpleNamespace

    from dang.tools.supabase_execution_persistence import ReservationOutcome

    context, dispatcher, request, executor = setup

    class DurablePersistence:
        async def reserve_idempotency(self, **kwargs):
            return SimpleNamespace(
                outcome=ReservationOutcome.IN_PROGRESS,
                lease_token=None,
                response={
                    "request_id": str(uuid4()),
                    "status": "accepted",
                    "workflow_execution_id": "n8n-execution-existing-42",
                    "result": None,
                    "error_code": None,
                    "message": "Workflow accepted",
                },
            )

    dispatcher._execution_persistence = DurablePersistence()
    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.ACCEPTED
    assert result.workflow_execution_id == "n8n-execution-existing-42"
    assert result.request_id == context.request_id
    assert executor.calls == 0



@pytest.mark.asyncio
async def test_ambiguous_external_post_is_persisted_as_accepted_not_failed(setup):
    from types import SimpleNamespace
    from uuid import uuid4

    from dang.tools.contracts import ExternalExecutionUncertain
    from dang.tools.supabase_execution_persistence import ReservationOutcome

    context, dispatcher, request, _ = setup
    lease_token = uuid4()

    class DurablePersistence:
        def __init__(self):
            self.accepted = []
            self.completed = []

        async def reserve_idempotency(self, **kwargs):
            return SimpleNamespace(
                outcome=ReservationOutcome.ACQUIRED,
                lease_token=lease_token,
                response=None,
            )

        async def mark_idempotency_accepted(self, **kwargs):
            self.accepted.append(kwargs)
            return True

        async def complete_idempotency(self, **kwargs):
            self.completed.append(kwargs)
            return True

    class AmbiguousExecutor:
        async def execute(self, payload):
            raise ExternalExecutionUncertain()

    persistence = DurablePersistence()
    dispatcher._execution_persistence = persistence
    dispatcher._executor = AmbiguousExecutor()

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.ACCEPTED
    assert result.error_code == "EXTERNAL_EXECUTION_UNCERTAIN"
    assert result.workflow_execution_id is None
    assert len(persistence.accepted) == 1
    assert persistence.accepted[0]["response"]["status"] == "accepted"
    assert persistence.accepted[0]["response"]["error_code"] == "EXTERNAL_EXECUTION_UNCERTAIN"
    assert persistence.accepted[0]["lease_token"] == lease_token
    assert persistence.completed == []


@pytest.mark.asyncio
async def test_accepted_external_execution_without_id_is_quarantined(setup):
    from types import SimpleNamespace
    from uuid import uuid4

    from dang.tools.supabase_execution_persistence import ReservationOutcome

    context, dispatcher, request, _ = setup
    lease_token = uuid4()

    class DurablePersistence:
        def __init__(self):
            self.accepted = []
            self.completed = []

        async def reserve_idempotency(self, **kwargs):
            return SimpleNamespace(
                outcome=ReservationOutcome.ACQUIRED,
                lease_token=lease_token,
                response=None,
            )

        async def mark_idempotency_accepted(self, **kwargs):
            self.accepted.append(kwargs)
            return True

        async def complete_idempotency(self, **kwargs):
            self.completed.append(kwargs)
            return True

    class MissingReferenceExecutor:
        async def execute(self, payload):
            return SimpleNamespace(
                status="accepted",
                result=None,
                execution_id=None,
                error_code=None,
                message="accepted but reference omitted",
            )

    persistence = DurablePersistence()
    dispatcher._execution_persistence = persistence
    dispatcher._executor = MissingReferenceExecutor()

    result = await dispatcher.dispatch(request, context)

    assert result.status == ExecutionStatus.ACCEPTED
    assert result.error_code == "EXTERNAL_EXECUTION_REFERENCE_MISSING"
    assert result.workflow_execution_id is None
    assert len(persistence.accepted) == 1
    assert persistence.completed == []
