from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

_spec = spec_from_file_location(
    "dang_staging_entrypoint", Path(__file__).resolve().parents[1] / "deploy/staging/app.py"
)
assert _spec is not None and _spec.loader is not None
_staging = module_from_spec(_spec)
_spec.loader.exec_module(_staging)
create_staging_app = _staging.create_staging_app


def test_free_staging_mounts_only_fixture_surfaces(monkeypatch):
    monkeypatch.delenv("DANG_STAGING_FIXTURE_TOKEN", raising=False)
    app = create_staging_app()
    paths = app.openapi()["paths"]
    assert "/v1/agent/run" not in paths
    assert "/v1/voice/live" not in paths
    with TestClient(app) as client:
        assert client.get("/health").json()["status"] == "ok"
        status = client.get("/staging").json()
        assert not status["provider_calls"] and not status["audio_loopback"]
        response = client.post("/v1/customer/demo-store/chat", json={"message": "چای موجوده؟"})
        assert response.json()["kind"] == "answered"


def test_free_staging_rejects_production_switches(monkeypatch):
    monkeypatch.setenv("DANG_GEMINI_LIVE_PILOT_ENABLED", "true")
    with pytest.raises(RuntimeError, match="production feature flags"):
        create_staging_app()


def test_free_staging_rejects_weak_fixture_token(monkeypatch):
    monkeypatch.setenv("DANG_STAGING_FIXTURE_TOKEN", "too-short")
    with pytest.raises(RuntimeError, match="fixture-only token"):
        create_staging_app()
