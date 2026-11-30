from __future__ import annotations

from pydantic import SecretStr
import pytest

from dang.core.config import Settings, get_settings


def test_settings_can_be_constructed_without_loading_process_environment() -> None:
    settings = Settings(
        supabase_url="https://example.supabase.co",
        supabase_secret_key=SecretStr("test-secret"),
    )

    assert settings.dang_audio_enabled is False
    assert settings.dang_operation_scheduler_enabled is False


def test_recovery_requires_its_existing_credentials_when_enabled() -> None:
    settings = Settings(
        supabase_url="https://example.supabase.co",
        supabase_secret_key=SecretStr("test-secret"),
        dang_recovery_enabled=True,
    )

    with pytest.raises(ValueError, match="N8N_API_BASE_URL"):
        settings.validate_runtime_requirements()


def test_settings_singleton_is_explicitly_loaded_and_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    get_settings.cache_clear()
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "test-secret")

    first = get_settings()
    second = get_settings()

    assert first is second
    assert first.supabase_url == "https://example.supabase.co"
    get_settings.cache_clear()
