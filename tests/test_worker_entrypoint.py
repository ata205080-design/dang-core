import asyncio

import pytest

from dang.worker_main import _account_deletion_worker_enabled, _boolean_setting


def test_boolean_setting_defaults_to_disabled(monkeypatch):
    monkeypatch.delenv("DANG_ACCOUNT_DELETION_WORKER_ENABLED", raising=False)
    assert _boolean_setting("DANG_ACCOUNT_DELETION_WORKER_ENABLED") is False


@pytest.mark.parametrize("value", ["yes", "1", "enabled", ""])
def test_boolean_setting_rejects_non_boolean_values(monkeypatch, value):
    monkeypatch.setenv("DANG_ACCOUNT_DELETION_WORKER_ENABLED", value)
    with pytest.raises(RuntimeError, match="must be true or false"):
        _boolean_setting("DANG_ACCOUNT_DELETION_WORKER_ENABLED")


def test_account_deletion_worker_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("DANG_ACCOUNT_DELETION_WORKER_ENABLED", raising=False)
    monkeypatch.delenv("DANG_ACCOUNT_DELETION_EXECUTION_ENABLED", raising=False)
    assert _account_deletion_worker_enabled() is False


def test_account_deletion_worker_requires_both_explicit_gates(monkeypatch):
    monkeypatch.setenv("DANG_ACCOUNT_DELETION_WORKER_ENABLED", "true")
    monkeypatch.setenv("DANG_ACCOUNT_DELETION_EXECUTION_ENABLED", "false")
    with pytest.raises(RuntimeError, match="execution is not explicitly enabled"):
        _account_deletion_worker_enabled()


def test_account_deletion_execution_cannot_be_enabled_without_worker(monkeypatch):
    monkeypatch.setenv("DANG_ACCOUNT_DELETION_WORKER_ENABLED", "false")
    monkeypatch.setenv("DANG_ACCOUNT_DELETION_EXECUTION_ENABLED", "true")
    with pytest.raises(RuntimeError, match="requires"):
        _account_deletion_worker_enabled()


def test_account_deletion_worker_requires_both_true(monkeypatch):
    monkeypatch.setenv("DANG_ACCOUNT_DELETION_WORKER_ENABLED", "true")
    monkeypatch.setenv("DANG_ACCOUNT_DELETION_EXECUTION_ENABLED", "true")
    assert _account_deletion_worker_enabled() is True


@pytest.mark.asyncio
async def test_worker_service_waits_for_shutdown_without_starting_deletion(monkeypatch):
    import dang.worker_main as worker_module

    monkeypatch.delenv("DANG_ACCOUNT_DELETION_WORKER_ENABLED", raising=False)
    monkeypatch.delenv("DANG_ACCOUNT_DELETION_EXECUTION_ENABLED", raising=False)
    entered = asyncio.Event()
    stopped = asyncio.Event()

    class Lifespan:
        async def __aenter__(self):
            entered.set()

        async def __aexit__(self, *_args):
            stopped.set()

    class Router:
        def lifespan_context(self, _application):
            return Lifespan()

    class App:
        router = Router()
        state = type("State", (), {})()

    async def run():
        stop = asyncio.Event()
        task = asyncio.create_task(
            worker_module.run_worker_service(stop, app_factory=App)
        )
        await entered.wait()
        stop.set()
        await task

    await run()
    assert stopped.is_set()
