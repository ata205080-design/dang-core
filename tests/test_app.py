from dataclasses import dataclass

from fastapi.testclient import TestClient

from dang.app import create_app


@dataclass(frozen=True)
class BatchResult:
    discovered: int
    processed: int


class RunnerFake:
    async def run_batch(self):
        return BatchResult(discovered=2, processed=2)


def test_recovery_endpoint_is_unavailable_without_explicit_configuration():
    response = TestClient(
        create_app(supabase_client=object())
    ).post("/internal/recovery/run-batch")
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
