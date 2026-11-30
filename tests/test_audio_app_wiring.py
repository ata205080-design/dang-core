from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient

from dang.app import create_app


class AudioRuntimeFake:
    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        self.closed = True


def test_audio_runtime_is_disabled_by_default(monkeypatch):
    monkeypatch.setenv("DANG_AUDIO_ENABLED", "false")

    application = create_app(supabase_client=object())

    assert application.state.audio_runtime is None


def test_audio_runtime_can_be_injected_and_is_closed_on_shutdown(monkeypatch):
    monkeypatch.setenv("DANG_AUDIO_ENABLED", "false")
    runtime = AudioRuntimeFake()
    application = create_app(supabase_client=object(), audio_runtime=runtime)

    with TestClient(application):
        assert application.state.audio_runtime is runtime
        assert not runtime.closed

    assert runtime.closed


def test_audio_runtime_flag_rejects_ambiguous_values(monkeypatch):
    monkeypatch.setenv("DANG_AUDIO_ENABLED", "yes")

    try:
        create_app(supabase_client=object())
    except RuntimeError as exc:
        assert "DANG_AUDIO_ENABLED must be true or false" in str(exc)
    else:
        raise AssertionError("Ambiguous audio flag should fail closed")
