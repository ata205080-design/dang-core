from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient

from dang.app import create_app
from dang.integrations.supabase_identity import AuthenticatedOrganizationUser
from dang.tools.recovery import ExternalExecutionState
from dang.tools.recovery_batch import RecoveryBatchRunner


@dataclass(frozen=True)
class BatchResult:
    discovered: int
    processed: int


class RunnerFake:
    async def run_batch(self):
        return BatchResult(discovered=2, processed=2)


class EmptyRecoverySupabaseFake:
    async def rpc(self, function_name, payload):
        assert function_name == "list_recoverable_agent_runs"
        assert payload == {"p_limit": 25}
        return []


def test_recovery_endpoint_is_unavailable_without_explicit_configuration():
    response = TestClient(create_app(supabase_client=object())).post(
        "/internal/recovery/run-batch"
    )
    assert response.status_code == 503


def test_recovery_endpoint_requires_shared_secret():
    client = TestClient(
        create_app(
            supabase_client=object(),
            recovery_batch_runner=RunnerFake(),
            recovery_webhook_key="secret",
        )
    )
    response = client.post(
        "/internal/recovery/run-batch",
        headers={"X-DANG-Recovery-Key": "wrong"},
    )
    assert response.status_code == 401


def test_recovery_endpoint_runs_only_on_authenticated_explicit_request():
    client = TestClient(
        create_app(
            supabase_client=object(),
            recovery_batch_runner=RunnerFake(),
            recovery_webhook_key="secret",
        )
    )
    response = client.post(
        "/internal/recovery/run-batch",
        headers={"X-DANG-Recovery-Key": "secret"},
    )
    assert response.status_code == 200
    assert response.json() == {"discovered": 2, "processed": 2}


class RecoveryExecutionObserverFake:
    async def get_execution_state(self, *, execution_target_ref, execution_id):
        return ExternalExecutionState(status="running")


def test_recovery_environment_wiring_requires_injected_observer(monkeypatch):
    monkeypatch.setenv("DANG_RECOVERY_ENABLED", "true")
    monkeypatch.setenv("DANG_RECOVERY_WEBHOOK_KEY", "test-webhook-key")

    with pytest.raises(RuntimeError, match="injected execution observer"):
        create_app(supabase_client=EmptyRecoverySupabaseFake())


def test_recovery_environment_wiring_builds_manual_batch_without_scheduler(monkeypatch):
    monkeypatch.setenv("DANG_RECOVERY_ENABLED", "true")
    monkeypatch.setenv("DANG_RECOVERY_WEBHOOK_KEY", "test-webhook-key")
    monkeypatch.setenv("DANG_RECOVERY_WORKER_ID", "api-recovery-test")

    application = create_app(
        supabase_client=EmptyRecoverySupabaseFake(),
        recovery_execution_observer=RecoveryExecutionObserverFake(),
    )

    assert isinstance(application.state.recovery_batch_runner, RecoveryBatchRunner)
    assert not hasattr(application.state, "recovery_scheduler")

    response = TestClient(application).post(
        "/internal/recovery/run-batch",
        headers={"X-DANG-Recovery-Key": "test-webhook-key"},
    )
    assert response.status_code == 200
    assert response.json() == {"discovered": 0, "processed": 0, "items": []}



class OperationWorkerFake:
    def __init__(self):
        self.calls = []

    async def run_once(self, *, limit=25):
        self.calls.append(limit)
        return BatchResult(discovered=limit, processed=limit - 1)


@dataclass(frozen=True)
class OperationBatchReportFake:
    claimed: int = 1
    succeeded: int = 1
    retry_scheduled: int = 0
    dead_lettered: int = 0
    quarantined: int = 0
    ignored: int = 0
    expired_operations_reconciled: int = 0


class SchedulerWorkerFake(OperationWorkerFake):
    async def run_once(self, *, limit=25):
        self.calls.append(limit)
        return OperationBatchReportFake()


class AgentCoreWithWorkerFake:
    def __init__(self, worker=None, ledger=None):
        self._operation_worker = worker
        self._operation_ledger = ledger


class IdentityProviderFake:
    def __init__(self, *, error=None):
        self.error = error
        self.calls = []

    async def authenticate(self, *, access_token, organization_id):
        self.calls.append((access_token, organization_id))
        if self.error:
            raise self.error
        from uuid import uuid4
        return AuthenticatedOrganizationUser(
            user_id=uuid4(),
            organization_id=organization_id,
            role="operator",
        )


class OperationLedgerStatusFake:
    def __init__(self, result):
        self.result = result
        self.calls = []

    async def get_status(self, *, organization_id, operation_id, access_token):
        self.calls.append((organization_id, operation_id, access_token))
        return self.result


def test_operation_worker_endpoint_is_unavailable_without_worker(monkeypatch):
    monkeypatch.delenv("DANG_OPERATION_WORKER_WEBHOOK_KEY", raising=False)
    response = TestClient(create_app(supabase_client=object())).post(
        "/internal/operations/run-batch",
        headers={"X-DANG-Operation-Worker-Key": "x" * 40},
    )
    assert response.status_code == 503


def test_operation_worker_endpoint_requires_explicit_secret(monkeypatch):
    monkeypatch.setenv("DANG_OPERATION_WORKER_WEBHOOK_KEY", "k" * 40)
    worker = OperationWorkerFake()
    client = TestClient(
        create_app(
            supabase_client=object(),
            agent_core=AgentCoreWithWorkerFake(worker),
        )
    )
    response = client.post(
        "/internal/operations/run-batch",
        headers={"X-DANG-Operation-Worker-Key": "wrong"},
    )
    assert response.status_code == 401
    assert worker.calls == []


def test_operation_worker_endpoint_runs_only_on_authenticated_manual_request(monkeypatch):
    monkeypatch.setenv("DANG_OPERATION_WORKER_WEBHOOK_KEY", "k" * 40)
    worker = OperationWorkerFake()
    client = TestClient(
        create_app(
            supabase_client=object(),
            agent_core=AgentCoreWithWorkerFake(worker),
        )
    )
    response = client.post(
        "/internal/operations/run-batch?limit=7",
        headers={"X-DANG-Operation-Worker-Key": "k" * 40},
    )
    assert response.status_code == 200
    assert response.json() == {"discovered": 7, "processed": 6}
    assert worker.calls == [7]



def test_operation_status_endpoint_requires_auth_and_returns_tenant_scoped_result():
    from uuid import uuid4

    organization_id, operation_id = uuid4(), uuid4()
    ledger = OperationLedgerStatusFake({
        "operation_id": str(operation_id),
        "request_id": "request-123",
        "status": "succeeded",
        "result": {"updated": 2},
        "error_code": None,
        "created_at": "2026-11-29T10:00:00+00:00",
        "updated_at": "2026-11-29T10:00:03+00:00",
        "completed_at": "2026-11-29T10:00:03+00:00",
    })
    identity = IdentityProviderFake()
    client = TestClient(
        create_app(
            supabase_client=object(),
            agent_core=AgentCoreWithWorkerFake(ledger=ledger),
            identity_provider=identity,
        )
    )

    response = client.get(
        f"/v1/operations/{operation_id}?organization_id={organization_id}",
        headers={"Authorization": "Bearer user-access-token"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "succeeded"
    assert response.json()["result"] == {"updated": 2}
    assert identity.calls == [("user-access-token", organization_id)]
    assert ledger.calls == [(organization_id, operation_id, "user-access-token")]


def test_operation_status_endpoint_rejects_missing_bearer_token():
    from uuid import uuid4

    organization_id, operation_id = uuid4(), uuid4()
    ledger = OperationLedgerStatusFake({})
    client = TestClient(
        create_app(
            supabase_client=object(),
            agent_core=AgentCoreWithWorkerFake(ledger=ledger),
            identity_provider=IdentityProviderFake(),
        )
    )

    response = client.get(
        f"/v1/operations/{operation_id}?organization_id={organization_id}"
    )

    assert response.status_code == 401
    assert ledger.calls == []


def test_operation_scheduler_is_disabled_by_default():
    application = create_app(supabase_client=object())
    assert application.state.operation_scheduler is None


def test_operation_scheduler_requires_an_operation_worker(monkeypatch):
    monkeypatch.setenv("DANG_OPERATION_SCHEDULER_ENABLED", "true")
    with pytest.raises(RuntimeError, match="requires DANG_OPERATION_WORKER_ENABLED"):
        create_app(supabase_client=object())


def test_operation_scheduler_starts_and_stops_with_fastapi_lifespan(monkeypatch):
    monkeypatch.setenv("DANG_OPERATION_WORKER_WEBHOOK_KEY", "k" * 40)
    monkeypatch.setenv("DANG_OPERATION_SCHEDULER_ENABLED", "true")
    monkeypatch.setenv("DANG_OPERATION_SCHEDULER_INTERVAL_SECONDS", "60")
    monkeypatch.setenv("DANG_OPERATION_SCHEDULER_BATCH_SIZE", "7")
    worker = OperationWorkerFake()
    application = create_app(
        supabase_client=object(),
        agent_core=AgentCoreWithWorkerFake(worker),
    )
    scheduler = application.state.operation_scheduler
    assert scheduler is not None

    with TestClient(application):
        assert scheduler.running
        job = scheduler.get_job("dang-operation-outbox-poll")
        assert job is not None
        assert job.kwargs == {}
        assert job.trigger.interval.total_seconds() == 60

    assert not scheduler.running


def test_operation_scheduler_poll_executes_worker_and_accepts_batch_report(monkeypatch):
    import asyncio

    monkeypatch.setenv("DANG_OPERATION_WORKER_WEBHOOK_KEY", "k" * 40)
    monkeypatch.setenv("DANG_OPERATION_SCHEDULER_ENABLED", "true")
    monkeypatch.setenv("DANG_OPERATION_SCHEDULER_INTERVAL_SECONDS", "60")
    monkeypatch.setenv("DANG_OPERATION_SCHEDULER_BATCH_SIZE", "7")
    worker = SchedulerWorkerFake()
    application = create_app(
        supabase_client=object(),
        agent_core=AgentCoreWithWorkerFake(worker),
    )
    scheduler = application.state.operation_scheduler
    job = scheduler.get_job("dang-operation-outbox-poll")

    assert job is not None
    asyncio.run(job.func())
    assert worker.calls == [7]


def test_operation_scheduler_rejects_invalid_interval(monkeypatch):
    monkeypatch.setenv("DANG_OPERATION_WORKER_WEBHOOK_KEY", "k" * 40)
    monkeypatch.setenv("DANG_OPERATION_SCHEDULER_ENABLED", "true")
    monkeypatch.setenv("DANG_OPERATION_SCHEDULER_INTERVAL_SECONDS", "0")
    with pytest.raises(RuntimeError, match="DANG_OPERATION_SCHEDULER_INTERVAL_SECONDS"):
        create_app(
            supabase_client=object(),
            agent_core=AgentCoreWithWorkerFake(OperationWorkerFake()),
        )


class OperationAcceptAgentFake:
    def __init__(self, result):
        self._operation_ledger = object()
        self.result = result
        self.calls = []

    async def accept_operation(self, *, request, context):
        self.calls.append((request, context))
        return self.result


def test_operation_accept_endpoint_authenticates_tenant_and_queues_operation():
    from uuid import uuid4

    from dang.tools.contracts import ExecutionStatus, ToolExecutionResult

    organization_id = uuid4()
    operation_id = uuid4()
    agent = OperationAcceptAgentFake(
        ToolExecutionResult(
            request_id=uuid4(),
            status=ExecutionStatus.ACCEPTED,
            operation_id=operation_id,
        )
    )
    identity = IdentityProviderFake()
    client = TestClient(
        create_app(
            supabase_client=object(),
            agent_core=agent,
            identity_provider=identity,
        )
    )

    response = client.post(
        "/v1/operations/accept",
        headers={"Authorization": "Bearer user-access-token"},
        json={
            "organization_id": str(organization_id),
            "request": {
                "tool_id": "inventory.update",
                "tool_version": "1",
                "arguments": {"sku": "A-100", "quantity": 4},
                "idempotency_key": "inventory-update-0001",
            },
        },
    )

    assert response.status_code == 202
    assert response.json()["operation_id"] == str(operation_id)
    assert identity.calls == [("user-access-token", organization_id)]
    request, context = agent.calls[0]
    assert request.tool_id == "inventory.update"
    assert context.organization_id == organization_id
    assert context.user_id is not None
    assert context.role == "operator"


def test_operation_accept_endpoint_rejects_missing_bearer_token():
    from uuid import uuid4

    from dang.tools.contracts import ExecutionStatus, ToolExecutionResult

    agent = OperationAcceptAgentFake(
        ToolExecutionResult(
            request_id=uuid4(),
            status=ExecutionStatus.ACCEPTED,
        )
    )
    response = TestClient(
        create_app(
            supabase_client=object(),
            agent_core=agent,
            identity_provider=IdentityProviderFake(),
        )
    ).post(
        "/v1/operations/accept",
        json={
            "organization_id": str(uuid4()),
            "request": {
                "tool_id": "inventory.update",
                "tool_version": "1",
                "arguments": {},
                "idempotency_key": "inventory-update-0002",
            },
        },
    )

    assert response.status_code == 401
    assert agent.calls == []


def test_operation_accept_endpoint_rejects_caller_supplied_actor_identity():
    from uuid import uuid4

    agent = OperationAcceptAgentFake(None)
    response = TestClient(
        create_app(
            supabase_client=object(),
            agent_core=agent,
            identity_provider=IdentityProviderFake(),
        )
    ).post(
        "/v1/operations/accept",
        headers={"Authorization": "Bearer user-access-token"},
        json={
            "organization_id": str(uuid4()),
            "user_id": str(uuid4()),
            "role": "owner",
            "request": {
                "tool_id": "inventory.update",
                "tool_version": "1",
                "arguments": {},
                "idempotency_key": "inventory-update-0003",
            },
        },
    )

    assert response.status_code == 422
    assert agent.calls == []



class KnowledgeWorkerFake:
    async def run_batch(self, *, limit=10):
        return type(
            "KnowledgeBatchReport",
            (),
            {"claimed": limit, "completed": limit - 1, "failed": 0, "deferred": 1},
        )()


def test_knowledge_worker_scheduler_is_disabled_by_default(monkeypatch):
    monkeypatch.setenv("DANG_KNOWLEDGE_ENABLED", "false")
    from types import SimpleNamespace

    monkeypatch.delenv("DANG_KNOWLEDGE_WORKER_ENABLED", raising=False)
    application = create_app(
        supabase_client=object(),
        knowledge_runtime=SimpleNamespace(worker=KnowledgeWorkerFake()),
    )
    assert application.state.knowledge_scheduler is None


def test_knowledge_worker_scheduler_requires_a_configured_worker(monkeypatch):
    monkeypatch.setenv("DANG_KNOWLEDGE_ENABLED", "false")
    monkeypatch.setenv("DANG_KNOWLEDGE_WORKER_ENABLED", "true")
    with pytest.raises(RuntimeError, match="requires a configured knowledge worker"):
        create_app(supabase_client=object())


def test_knowledge_worker_scheduler_starts_and_stops_with_fastapi_lifespan(monkeypatch):
    monkeypatch.setenv("DANG_KNOWLEDGE_ENABLED", "false")
    from types import SimpleNamespace

    monkeypatch.setenv("DANG_KNOWLEDGE_WORKER_ENABLED", "true")
    monkeypatch.setenv("DANG_KNOWLEDGE_WORKER_INTERVAL_SECONDS", "30")
    monkeypatch.setenv("DANG_KNOWLEDGE_WORKER_BATCH_SIZE", "6")
    application = create_app(
        supabase_client=object(),
        knowledge_runtime=SimpleNamespace(worker=KnowledgeWorkerFake()),
    )
    scheduler = application.state.knowledge_scheduler
    assert scheduler is not None

    with TestClient(application):
        assert scheduler.running
        job = scheduler.get_job("dang-knowledge-ingestion-poll")
        assert job is not None
        assert job.trigger.interval.total_seconds() == 30

    assert not scheduler.running


def test_knowledge_worker_scheduler_poll_uses_configured_batch_size(monkeypatch):
    monkeypatch.setenv("DANG_KNOWLEDGE_ENABLED", "false")
    import asyncio
    from types import SimpleNamespace

    class RecordingKnowledgeWorker(KnowledgeWorkerFake):
        def __init__(self):
            self.calls = []

        async def run_batch(self, *, limit=10):
            self.calls.append(limit)
            return await super().run_batch(limit=limit)

    monkeypatch.setenv("DANG_KNOWLEDGE_WORKER_ENABLED", "true")
    monkeypatch.setenv("DANG_KNOWLEDGE_WORKER_BATCH_SIZE", "7")
    worker = RecordingKnowledgeWorker()
    application = create_app(
        supabase_client=object(),
        knowledge_runtime=SimpleNamespace(worker=worker),
    )
    job = application.state.knowledge_scheduler.get_job("dang-knowledge-ingestion-poll")

    assert job is not None
    asyncio.run(job.func())
    assert worker.calls == [7]



def test_workflow_engine_coordinator_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("DANG_WORKFLOW_ENGINE_ENABLED", raising=False)

    application = create_app(supabase_client=object())

    assert application.state.runtime.workflow_engine is None
    assert application.state.workflow_engine is None
    assert application.state.runtime.workflow_node_executor is None
    assert application.state.workflow_node_executor is None
    assert application.state.runtime.workflow_trigger_service is None
    assert application.state.workflow_trigger_service is None


def test_workflow_engine_coordinator_reuses_the_shared_supabase_client(monkeypatch):
    class RpcClientFake:
        async def rpc(self, function_name, payload):
            raise AssertionError("Runtime composition must not call RPCs")

    client = RpcClientFake()
    monkeypatch.setenv("DANG_WORKFLOW_ENGINE_ENABLED", "true")

    application = create_app(supabase_client=client)
    engine = application.state.runtime.workflow_engine

    assert engine is not None
    assert application.state.workflow_engine is engine
    assert engine._repository._client is client
    assert application.state.runtime.workflow_node_executor is None


def test_workflow_trigger_service_is_composed_over_the_shared_engine(monkeypatch):
    class RpcClientFake:
        async def rpc(self, function_name, payload):
            raise AssertionError("Runtime composition must not call RPCs")

    client = RpcClientFake()
    monkeypatch.setenv("DANG_WORKFLOW_ENGINE_ENABLED", "true")
    application = create_app(supabase_client=client)

    engine = application.state.runtime.workflow_engine
    trigger_service = application.state.runtime.workflow_trigger_service

    assert trigger_service is not None
    assert application.state.workflow_trigger_service is trigger_service
    assert trigger_service._engine is engine


def test_workflow_engine_gate_rejects_invalid_values(monkeypatch):
    monkeypatch.setenv("DANG_WORKFLOW_ENGINE_ENABLED", "yes")

    with pytest.raises(RuntimeError, match="DANG_WORKFLOW_ENGINE_ENABLED"):
        create_app(supabase_client=object())



def test_workflow_node_executor_reuses_the_existing_agent_core(monkeypatch):
    class RpcClientFake:
        async def rpc(self, function_name, payload):
            raise AssertionError("Runtime composition must not call RPCs")

    client = RpcClientFake()
    agent_core = object()
    monkeypatch.setenv("DANG_WORKFLOW_ENGINE_ENABLED", "true")

    application = create_app(supabase_client=client, agent_core=agent_core)
    executor = application.state.runtime.workflow_node_executor

    assert executor is not None
    assert executor._agent_core is agent_core
    assert application.state.workflow_node_executor is executor


class WorkflowWaitEngineFake:
    def __init__(self):
        self.calls = []

    async def release_due_waits(self, *, limit=100):
        self.calls.append(limit)
        return 2


def test_workflow_wait_scheduler_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("DANG_WORKFLOW_ENGINE_ENABLED", raising=False)
    monkeypatch.delenv("DANG_WORKFLOW_SCHEDULER_ENABLED", raising=False)
    application = create_app(supabase_client=object())
    assert application.state.runtime.workflow_scheduler is None
    assert application.state.workflow_scheduler is None


def test_workflow_wait_scheduler_requires_workflow_engine(monkeypatch):
    monkeypatch.setenv("DANG_WORKFLOW_SCHEDULER_ENABLED", "true")
    monkeypatch.setenv("DANG_WORKFLOW_ENGINE_ENABLED", "false")
    with pytest.raises(RuntimeError, match="requires DANG_WORKFLOW_ENGINE_ENABLED"):
        create_app(supabase_client=object())


def test_workflow_wait_scheduler_starts_and_stops_with_fastapi_lifespan(monkeypatch):
    monkeypatch.setenv("DANG_WORKFLOW_ENGINE_ENABLED", "true")
    monkeypatch.setenv("DANG_WORKFLOW_SCHEDULER_ENABLED", "true")
    monkeypatch.setenv("DANG_WORKFLOW_SCHEDULER_INTERVAL_SECONDS", "45")
    monkeypatch.setenv("DANG_WORKFLOW_SCHEDULER_BATCH_SIZE", "9")
    application = create_app(supabase_client=object())
    scheduler = application.state.workflow_scheduler
    assert scheduler is not None

    with TestClient(application):
        assert scheduler.running
        job = scheduler.get_job("dang-workflow-due-wait-release")
        assert job is not None
        assert job.trigger.interval.total_seconds() == 45

    assert not scheduler.running


def test_workflow_wait_scheduler_polls_due_waits_with_bounded_batch(monkeypatch):
    import asyncio
    from dang.workflows.scheduler import build_workflow_scheduler

    monkeypatch.setenv("DANG_WORKFLOW_SCHEDULER_BATCH_SIZE", "11")
    engine = WorkflowWaitEngineFake()
    scheduler = build_workflow_scheduler(engine=engine, enabled=True)
    job = scheduler.get_job("dang-workflow-due-wait-release")

    assert job is not None
    asyncio.run(job.func())
    assert engine.calls == [11]


def test_workflow_wait_scheduler_rejects_invalid_interval(monkeypatch):
    monkeypatch.setenv("DANG_WORKFLOW_SCHEDULER_INTERVAL_SECONDS", "0")
    from dang.workflows.scheduler import build_workflow_scheduler

    with pytest.raises(RuntimeError, match="DANG_WORKFLOW_SCHEDULER_INTERVAL_SECONDS"):
        build_workflow_scheduler(engine=WorkflowWaitEngineFake(), enabled=True)
