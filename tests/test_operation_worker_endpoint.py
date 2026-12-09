from types import SimpleNamespace

from fastapi.testclient import TestClient

from dang.app import create_app
from dang.tools.operation_worker import OutboxBatchReport


class OperationWorkerFake:
    def __init__(self):
        self.calls = []

    async def run_once(self, *, limit=25):
        self.calls.append(limit)
        return OutboxBatchReport(claimed=limit, succeeded=limit)


def test_internal_operation_worker_route_keeps_constant_time_key_gate(monkeypatch):
    worker = OperationWorkerFake()
    monkeypatch.setenv("DANG_OPERATION_WORKER_WEBHOOK_KEY", "w" * 40)
    app = create_app(
        supabase_client=object(),
        agent_core=SimpleNamespace(
            _operation_worker=worker,
            _operation_ledger=object(),
        ),
    )
    client = TestClient(app)

    assert "/internal/operations/run-batch" not in app.openapi()["paths"]

    denied = client.post(
        "/internal/operations/run-batch",
        headers={"X-DANG-Operation-Worker-Key": "wrong"},
    )
    assert denied.status_code == 401
    assert worker.calls == []

    accepted = client.post(
        "/internal/operations/run-batch?limit=3",
        headers={"X-DANG-Operation-Worker-Key": "w" * 40},
    )
    assert accepted.status_code == 200
    assert accepted.json()["claimed"] == 3
    assert accepted.json()["succeeded"] == 3
    assert worker.calls == [3]


def test_internal_operation_worker_route_fails_closed_without_configured_key(monkeypatch):
    worker = OperationWorkerFake()
    monkeypatch.delenv("DANG_OPERATION_WORKER_WEBHOOK_KEY", raising=False)
    app = create_app(
        supabase_client=object(),
        agent_core=SimpleNamespace(
            _operation_worker=worker,
            _operation_ledger=object(),
        ),
    )

    response = TestClient(app).post(
        "/internal/operations/run-batch",
        headers={"X-DANG-Operation-Worker-Key": "w" * 40},
    )

    assert response.status_code == 503
    assert worker.calls == []
