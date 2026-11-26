from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient

from dang.app import create_app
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


def test_recovery_environment_wiring_is_opt_in_and_fails_closed(monkeypatch):
    monkeypatch.setenv("DANG_RECOVERY_ENABLED", "true")
    monkeypatch.delenv("N8N_API_BASE_URL", raising=False)
    monkeypatch.delenv("N8N_API_KEY", raising=False)
    monkeypatch.delenv("DANG_RECOVERY_WEBHOOK_KEY", raising=False)

    with pytest.raises(RuntimeError, match="DANG_RECOVERY_ENABLED requires"):
        create_app(supabase_client=EmptyRecoverySupabaseFake())


def test_recovery_environment_wiring_builds_manual_batch_without_scheduler(monkeypatch):
    monkeypatch.setenv("DANG_RECOVERY_ENABLED", "true")
    monkeypatch.setenv("N8N_API_BASE_URL", "https://n8n.example.test")
    monkeypatch.setenv("N8N_API_KEY", "test-api-key")
    monkeypatch.setenv("DANG_RECOVERY_WEBHOOK_KEY", "test-webhook-key")
    monkeypatch.setenv("DANG_RECOVERY_WORKER_ID", "api-recovery-test")

    application = create_app(supabase_client=EmptyRecoverySupabaseFake())

    assert isinstance(application.state.recovery_batch_runner, RecoveryBatchRunner)
    assert not hasattr(application.state, "recovery_scheduler")

    response = TestClient(application).post(
        "/internal/recovery/run-batch",
        headers={"X-DANG-Recovery-Key": "test-webhook-key"},
    )
    assert response.status_code == 200
    assert response.json() == {"discovered": 0, "processed": 0, "items": []}
