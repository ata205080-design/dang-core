from __future__ import annotations

import pytest
from pydantic import SecretStr

from dang.core.config import Settings, get_settings


def test_settings_can_be_constructed_without_loading_process_environment() -> None:
    settings = Settings(
        supabase_url="https://example.supabase.co",
        supabase_secret_key=SecretStr("test-secret"),
    )

    assert settings.dang_audio_enabled is False
    assert settings.dang_firebase_linked_session_required is False
    assert settings.dang_operation_worker_enabled is False
    assert settings.dang_operation_worker_id == "dang-operation-worker"
    assert settings.dang_operation_scheduler_enabled is False
    assert settings.dang_operation_scheduler_interval_seconds == 5
    assert settings.dang_operation_scheduler_batch_size == 25
    assert settings.dang_knowledge_worker_interval_seconds == 5
    assert settings.dang_knowledge_worker_batch_size == 10
    assert settings.dang_knowledge_worker_poll_seconds == 2.0
    assert settings.dang_egress_policy_enforced is False
    assert settings.dang_harness_max_wall_time_seconds == 300
    assert settings.dang_harness_max_steps == 12
    assert settings.dang_harness_max_tool_calls == 20
    assert settings.dang_harness_max_model_calls == 30
    assert settings.dang_harness_max_total_tokens == 100_000
    assert settings.dang_harness_max_cost_microusd == 5_000_000
    assert settings.dang_harness_require_usage_metadata is False
    assert settings.dang_harness_require_cost_metadata is False
    assert settings.dang_llm_max_output_tokens == 8192
    assert settings.dang_llm_preferred_providers == "gemini,ollama,openai"
    assert settings.dang_llm_allow_cloud is True
    assert settings.google_cloud_region == ""
    assert settings.dang_audio_stt_model == "gemini-3.8-flash"
    assert settings.dang_audio_tts_model == "gemini-3.8-flash-tts"
    assert settings.dang_audio_max_upload_bytes == 14 * 1024 * 1024
    assert settings.dang_embedding_device == "cpu"
    assert settings.dang_embedding_max_length == 1024
    assert settings.dang_embedding_server_batch_size == 8
    assert settings.dang_embedding_port == 8081
    assert settings.log_level == "INFO"
    assert settings.google_cloud_model_catalog_location == "us-central1"
    assert settings.google_play_package_name == ""


def test_recovery_requires_its_signed_webhook_secret_when_enabled() -> None:
    settings = Settings(
        supabase_url="https://example.supabase.co",
        supabase_secret_key=SecretStr("test-secret"),
        dang_recovery_enabled=True,
    )

    with pytest.raises(ValueError, match="DANG_RECOVERY_WEBHOOK_KEY"):
        settings.validate_runtime_requirements()


def test_settings_read_current_environment_on_each_explicit_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SUPABASE_URL", "https://first.example.supabase.co")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "first-secret")
    first = get_settings()

    monkeypatch.setenv("SUPABASE_URL", "https://second.example.supabase.co")
    second = get_settings()

    assert first.supabase_url == "https://first.example.supabase.co"
    assert second.supabase_url == "https://second.example.supabase.co"
    assert first is not second


def test_legacy_feature_flags_only_enable_on_true(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DANG_RECOVERY_ENABLED", "yes")
    monkeypatch.setenv("DANG_KNOWLEDGE_ENABLED", "1")
    settings = get_settings()

    assert settings.dang_recovery_enabled is False
    assert settings.dang_knowledge_enabled is False


@pytest.mark.parametrize("value", ["yes", "1", "enabled", ""])
def test_strict_feature_flags_reject_non_boolean_values(
    monkeypatch: pytest.MonkeyPatch,
    value: str,
) -> None:
    monkeypatch.setenv("DANG_AUDIO_ENABLED", value)

    with pytest.raises(ValueError):
        get_settings()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("DANG_OPERATION_SCHEDULER_INTERVAL_SECONDS", "0"),
        ("DANG_OPERATION_SCHEDULER_INTERVAL_SECONDS", "301"),
        ("DANG_OPERATION_SCHEDULER_BATCH_SIZE", "0"),
        ("DANG_OPERATION_SCHEDULER_BATCH_SIZE", "101"),
        ("DANG_OPERATION_SCHEDULER_BATCH_SIZE", "not-an-integer"),
    ],
)
def test_operation_scheduler_settings_are_bounded_and_typed(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str,
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError):
        get_settings()


def test_operation_scheduler_settings_accept_configured_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DANG_OPERATION_SCHEDULER_INTERVAL_SECONDS", "15")
    monkeypatch.setenv("DANG_OPERATION_SCHEDULER_BATCH_SIZE", "40")

    settings = get_settings()

    assert settings.dang_operation_scheduler_interval_seconds == 15
    assert settings.dang_operation_scheduler_batch_size == 40


def test_operation_worker_flag_uses_strict_boolean_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DANG_OPERATION_WORKER_ENABLED", "yes")

    with pytest.raises(ValueError):
        get_settings()


def test_operation_worker_configuration_is_loaded_without_exposing_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DANG_OPERATION_WORKER_ENABLED", "true")
    monkeypatch.setenv("DANG_OPERATION_WORKER_ID", "worker-test-01")
    monkeypatch.setenv("DANG_OPERATION_WORKER_WEBHOOK_KEY", "x" * 40)

    settings = get_settings()

    assert settings.dang_operation_worker_enabled is True
    assert settings.dang_operation_worker_id == "worker-test-01"
    assert settings.dang_operation_worker_webhook_key.get_secret_value() == "x" * 40
    assert "x" * 40 not in repr(settings)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("DANG_KNOWLEDGE_WORKER_INTERVAL_SECONDS", "0"),
        ("DANG_KNOWLEDGE_WORKER_INTERVAL_SECONDS", "301"),
        ("DANG_KNOWLEDGE_WORKER_BATCH_SIZE", "0"),
        ("DANG_KNOWLEDGE_WORKER_BATCH_SIZE", "51"),
        ("DANG_KNOWLEDGE_WORKER_BATCH_SIZE", "invalid"),
    ],
)
def test_knowledge_scheduler_settings_are_bounded_and_typed(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str,
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError):
        get_settings()


def test_knowledge_scheduler_settings_accept_configured_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DANG_KNOWLEDGE_WORKER_INTERVAL_SECONDS", "20")
    monkeypatch.setenv("DANG_KNOWLEDGE_WORKER_BATCH_SIZE", "10")

    settings = get_settings()

    assert settings.dang_knowledge_worker_interval_seconds == 20
    assert settings.dang_knowledge_worker_batch_size == 10


@pytest.mark.parametrize("value", ["0", "0.09", "60.1", "invalid"])
def test_knowledge_worker_poll_interval_is_bounded_and_typed(
    monkeypatch: pytest.MonkeyPatch,
    value: str,
) -> None:
    monkeypatch.setenv("DANG_KNOWLEDGE_WORKER_POLL_SECONDS", value)

    with pytest.raises(ValueError):
        get_settings()


def test_knowledge_worker_poll_interval_accepts_configured_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DANG_KNOWLEDGE_WORKER_POLL_SECONDS", "3.5")

    assert get_settings().dang_knowledge_worker_poll_seconds == 3.5


@pytest.mark.parametrize("value", ["yes", "1", "TRUE-ish", ""])
def test_egress_attestation_requires_exact_boolean_value(
    monkeypatch: pytest.MonkeyPatch,
    value: str,
) -> None:
    monkeypatch.setenv("DANG_EGRESS_POLICY_ENFORCED", value)

    with pytest.raises(ValueError):
        get_settings()


def test_egress_attestation_accepts_exact_true_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DANG_EGRESS_POLICY_ENFORCED", "true")

    assert get_settings().dang_egress_policy_enforced is True


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("DANG_HARNESS_MAX_WALL_TIME_SECONDS", "0"),
        ("DANG_HARNESS_MAX_WALL_TIME_SECONDS", "3601"),
        ("DANG_HARNESS_MAX_STEPS", "101"),
        ("DANG_HARNESS_MAX_TOOL_CALLS", "201"),
        ("DANG_HARNESS_MAX_MODEL_CALLS", "301"),
        ("DANG_HARNESS_MAX_TOTAL_TOKENS", "2000001"),
        ("DANG_HARNESS_MAX_COST_MICROUSD", "100000001"),
        ("DANG_HARNESS_MAX_STEPS", "not-an-integer"),
    ],
)
def test_harness_budgets_are_bounded_and_typed(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str,
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError):
        get_settings()


@pytest.mark.parametrize("name", [
    "DANG_HARNESS_REQUIRE_USAGE_METADATA",
    "DANG_HARNESS_REQUIRE_COST_METADATA",
])
def test_harness_metadata_flags_are_strict_booleans(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> None:
    monkeypatch.setenv(name, "yes")

    with pytest.raises(ValueError):
        get_settings()


def test_harness_budgets_accept_configured_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DANG_HARNESS_MAX_WALL_TIME_SECONDS", "120")
    monkeypatch.setenv("DANG_HARNESS_MAX_TOOL_CALLS", "7")
    monkeypatch.setenv("DANG_HARNESS_MAX_TOTAL_TOKENS", "50000")
    monkeypatch.setenv("DANG_HARNESS_REQUIRE_USAGE_METADATA", "true")
    monkeypatch.setenv("DANG_HARNESS_REQUIRE_COST_METADATA", "true")

    settings = get_settings()

    assert settings.dang_harness_max_wall_time_seconds == 120
    assert settings.dang_harness_max_tool_calls == 7
    assert settings.dang_harness_max_total_tokens == 50000
    assert settings.dang_harness_require_usage_metadata is True
    assert settings.dang_harness_require_cost_metadata is True


def test_settings_capture_only_managed_dynamic_api_and_mcp_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DANG_API_SECRET_INVENTORY", "api-secret-value-123456")
    monkeypatch.setenv("DANG_MCP_SECRET_CRM", "mcp-secret-value-123456")
    monkeypatch.setenv("OTHER_SECRET", "must-not-be-captured")

    settings = get_settings()

    assert settings.get_dynamic_secret("DANG_API_SECRET_INVENTORY") == "api-secret-value-123456"
    assert settings.get_dynamic_secret("DANG_MCP_SECRET_CRM") == "mcp-secret-value-123456"
    assert settings.get_dynamic_secret("DANG_API_SECRET_MISSING") == ""
    assert "api-secret-value-123456" not in repr(settings)
    assert "mcp-secret-value-123456" not in repr(settings)
    with pytest.raises(ValueError, match="managed namespace"):
        settings.get_dynamic_secret("SUPABASE_SERVICE_ROLE_KEY")


@pytest.mark.parametrize("value", ["0", "65537", "not-an-integer"])
def test_llm_max_output_tokens_are_bounded_and_typed(
    monkeypatch: pytest.MonkeyPatch,
    value: str,
) -> None:
    monkeypatch.setenv("DANG_LLM_MAX_OUTPUT_TOKENS", value)

    with pytest.raises(ValueError):
        get_settings()


@pytest.mark.parametrize(
    "name",
    [
        "DANG_LLM_GEMINI_PREVIEW_MODELS_ENABLED",
        "DANG_LLM_REQUIRE_LOCAL",
        "DANG_LLM_ALLOW_CLOUD",
    ],
)
def test_llm_policy_flags_require_exact_booleans(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> None:
    monkeypatch.setenv(name, "yes")

    with pytest.raises(ValueError):
        get_settings()


def test_llm_provider_credentials_are_secret_strings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DANG_LLM_GEMINI_API_KEY", "gemini-private-key")
    monkeypatch.setenv("GEMINI_API_KEY", "legacy-gemini-key")
    monkeypatch.setenv("DANG_LLM_OPENAI_API_KEY", "openai-private-key")

    settings = get_settings()

    assert settings.dang_llm_gemini_api_key.get_secret_value() == "gemini-private-key"
    assert settings.gemini_api_key.get_secret_value() == "legacy-gemini-key"
    assert settings.dang_llm_openai_api_key.get_secret_value() == "openai-private-key"
    assert "gemini-private-key" not in repr(settings)
    assert "openai-private-key" not in repr(settings)


@pytest.mark.parametrize("value", ["1023", "14680065", "invalid"])
def test_audio_upload_limit_is_bounded_and_typed(
    monkeypatch: pytest.MonkeyPatch,
    value: str,
) -> None:
    monkeypatch.setenv("DANG_AUDIO_MAX_UPLOAD_BYTES", value)

    with pytest.raises(ValueError):
        get_settings()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("DANG_EMBEDDING_MAX_LENGTH", "0"),
        ("DANG_EMBEDDING_MAX_LENGTH", "8193"),
        ("DANG_EMBEDDING_SERVER_BATCH_SIZE", "0"),
        ("DANG_EMBEDDING_SERVER_BATCH_SIZE", "33"),
        ("DANG_EMBEDDING_PORT", "65536"),
    ],
)
def test_local_embedding_server_settings_are_bounded(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str,
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError):
        get_settings()


def test_embedding_fp16_flag_is_strict(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DANG_EMBEDDING_USE_FP16", "yes")

    with pytest.raises(ValueError):
        get_settings()


@pytest.mark.parametrize("value", ["TRACE", "VERBOSE", ""])
def test_log_level_rejects_unsupported_values(
    monkeypatch: pytest.MonkeyPatch,
    value: str,
) -> None:
    monkeypatch.setenv("LOG_LEVEL", value)

    with pytest.raises(ValueError, match="LOG_LEVEL"):
        get_settings()


def test_log_level_normalizes_supported_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", "warning")

    assert get_settings().log_level == "WARNING"


def test_knowledge_worker_standalone_batch_preserves_legacy_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DANG_KNOWLEDGE_WORKER_BATCH_SIZE", raising=False)

    settings = get_settings()

    assert settings.dang_knowledge_worker_batch_size == 10
    assert settings.dang_knowledge_worker_standalone_batch_size == 4


def test_knowledge_worker_batch_override_is_shared_by_both_runtime_modes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DANG_KNOWLEDGE_WORKER_BATCH_SIZE", "4")

    settings = get_settings()

    assert settings.dang_knowledge_worker_batch_size == 4
    assert settings.dang_knowledge_worker_standalone_batch_size == 4


def test_google_play_service_account_is_secret_string(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GOOGLE_PLAY_PACKAGE_NAME", "com.example.dang")
    monkeypatch.setenv("GOOGLE_PLAY_SERVICE_ACCOUNT_JSON", '{"private_key":"test"}')
    monkeypatch.setenv("GOOGLE_PLAY_RTDN_AUDIENCE", "https://api.example.test/rtdn")
    monkeypatch.setenv(
        "GOOGLE_PLAY_RTDN_SERVICE_ACCOUNT_EMAIL",
        "pubsub@example.iam.gserviceaccount.com",
    )

    settings = get_settings()

    assert settings.google_play_package_name == "com.example.dang"
    assert settings.google_play_service_account_json.get_secret_value() == '{"private_key":"test"}'
    assert settings.google_play_rtdn_audience == "https://api.example.test/rtdn"
    assert settings.google_play_rtdn_service_account_email == "pubsub@example.iam.gserviceaccount.com"
    assert '{"private_key":"test"}' not in repr(settings)



def test_celery_worker_requires_an_authenticated_broker_setting() -> None:
    settings = Settings(dang_celery_enabled=True)

    with pytest.raises(ValueError, match="DANG_CELERY_BROKER_URL"):
        settings.validate_runtime_requirements(require_supabase=False)


def test_core_recovery_does_not_require_external_automation_provider_settings() -> None:
    settings = Settings(
        supabase_url="https://example.supabase.co",
        supabase_secret_key=SecretStr("test-secret"),
        dang_recovery_enabled=True,
        dang_recovery_webhook_key=SecretStr("x" * 40),
    )

    settings.validate_runtime_requirements()


def test_firebase_linked_session_rollout_gate_uses_strict_boolean_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DANG_FIREBASE_LINKED_SESSION_REQUIRED", "true")
    settings = get_settings()
    assert settings.dang_firebase_linked_session_required is True


@pytest.mark.parametrize("value", ["yes", "1", "enabled", ""])
def test_firebase_linked_session_rollout_gate_rejects_ambiguous_values(
    monkeypatch: pytest.MonkeyPatch,
    value: str,
) -> None:
    monkeypatch.setenv("DANG_FIREBASE_LINKED_SESSION_REQUIRED", value)
    with pytest.raises(ValueError):
        get_settings()


def test_linked_session_enforcement_requires_firebase_project_id() -> None:
    settings = Settings(dang_firebase_linked_session_required=True)

    with pytest.raises(
        ValueError,
        match="DANG_FIREBASE_LINKED_SESSION_REQUIRED requires DANG_FIREBASE_PROJECT_ID",
    ):
        settings.validate_runtime_requirements(require_supabase=False)
