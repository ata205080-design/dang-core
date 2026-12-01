from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient

from dang.app import create_app
from dang.integrations.supabase_identity import AuthenticatedOrganizationUser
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


class RecoveryObserverFake:
    async def get_execution_state(self, *, workflow_id, execution_id):
        raise AssertionError("No external execution should be observed in an empty batch")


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


def test_recovery_environment_wiring_is_opt_in_and_fails_closed(monkeypatch):
    monkeypatch.setenv("DANG_RECOVERY_ENABLED", "true")
    monkeypatch.delenv("DANG_RECOVERY_WEBHOOK_KEY", raising=False)

    with pytest.raises(RuntimeError, match="DANG_RECOVERY_ENABLED requires"):
        create_app(supabase_client=EmptyRecoverySupabaseFake())



def test_recovery_environment_wiring_requires_egress_policy_acknowledgement(monkeypatch):
    monkeypatch.setenv("DANG_RECOVERY_ENABLED", "true")
    monkeypatch.setenv("DANG_RECOVERY_WEBHOOK_KEY", "test-webhook-key")
    monkeypatch.setenv("DANG_EGRESS_POLICY_ENFORCED", "false")

    with pytest.raises(RuntimeError, match="DANG_EGRESS_POLICY_ENFORCED=true"):
        create_app(supabase_client=EmptyRecoverySupabaseFake(), recovery_observer=RecoveryObserverFake())


def test_recovery_environment_wiring_builds_manual_batch_without_scheduler(monkeypatch):
    monkeypatch.setenv("DANG_EGRESS_POLICY_ENFORCED", "true")
    monkeypatch.setenv("DANG_EGRESS_PROXY_URL", "http://127.0.0.1:3128")
    monkeypatch.setenv("DANG_RECOVERY_ENABLED", "true")
    monkeypatch.setenv("N8N_API_BASE_URL", "https://n8n.example.test")
    monkeypatch.setenv("N8N_API_KEY", "test-api-key-material-long-enough-12345")
    monkeypatch.setenv("DANG_RECOVERY_WEBHOOK_KEY", "test-webhook-key")
    monkeypatch.setenv("DANG_RECOVERY_WORKER_ID", "api-recovery-test")

    application = create_app(
        supabase_client=EmptyRecoverySupabaseFake(),
        recovery_observer=RecoveryObserverFake(),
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


def test_app_exposes_the_single_validated_settings_snapshot(monkeypatch):
    monkeypatch.setenv("DANG_LLM_LANGUAGES", "fa,en,ar")
    monkeypatch.setenv("DANG_HARNESS_MAX_STEPS", "15")

    application = create_app(supabase_client=object())

    assert application.state.settings.dang_llm_languages == "fa,en,ar"
    assert application.state.settings.dang_harness_max_steps == 15
    assert application.state.settings.dang_egress_policy_enforced is False
