from __future__ import annotations

import os
import re
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Validated environment settings for the existing DANG API runtime.

    Loading is explicit: importing this module never reads the environment.
    This model covers the API startup path plus the worker and Harness
    configuration explicitly migrated to it. Other package-level consumers
    remain environment-backed until their contracts are audited and migrated.
    """

    model_config = SettingsConfigDict(
        case_sensitive=False,
        extra="ignore",
        validate_default=True,
    )

    log_level: str = "INFO"
    supabase_url: str = ""
    supabase_secret_key: SecretStr = SecretStr("")
    dang_environment: Literal["development", "test", "staging", "production"] = "production"
    dang_firebase_project_id: str = ""
    dang_firebase_check_revoked: bool = True
    dang_firebase_linked_session_required: bool = False
    dang_chat_memberships_json: str = "{}"
    dang_chat_allow_environment_memberships: bool = False
    dang_chat_gemini_model: str = "gemini-3.8-flash"
    dang_chat_quota_redis_url: SecretStr = SecretStr("")
    dang_chat_allow_in_memory_quota: bool = False
    dang_chat_quota_requests_per_minute: int = 20

    dang_celery_enabled: bool = False
    dang_celery_broker_url: SecretStr = SecretStr("")
    dang_recovery_enabled: bool = False
    dang_recovery_webhook_key: SecretStr = SecretStr("")
    dang_recovery_batch_limit: int = 25
    dang_recovery_max_concurrency: int = 4
    dang_recovery_worker_id: str = ""

    dang_knowledge_enabled: bool = False
    dang_audio_enabled: bool = False
    dang_agent_core_enabled: bool = False
    dang_conversation_memory_enabled: bool = False
    dang_operation_worker_enabled: bool = False
    dang_operation_worker_id: str = "dang-operation-worker"
    dang_operation_scheduler_enabled: bool = False
    dang_operation_scheduler_interval_seconds: int = 5
    dang_operation_scheduler_batch_size: int = 25
    dang_knowledge_worker_enabled: bool = False
    dang_knowledge_worker_interval_seconds: int = 5
    dang_knowledge_worker_batch_size: int = 10
    dang_knowledge_worker_standalone_batch_size: int = Field(
        default=4, validation_alias="DANG_KNOWLEDGE_WORKER_BATCH_SIZE"
    )
    dang_knowledge_worker_poll_seconds: float = 2.0
    dang_operation_worker_webhook_key: SecretStr = SecretStr("")

    dang_egress_policy_enforced: bool = False
    dang_egress_proxy_url: str = ""

    dang_api_targets_json: str = ""
    dang_mcp_targets_json: str = ""

    dang_llm_languages: str = ""
    dang_llm_max_output_tokens: int = 8192
    dang_llm_gemini_api_key: SecretStr = SecretStr("")
    gemini_api_key: SecretStr = SecretStr("")
    dang_llm_gemini_model: str = ""
    dang_llm_gemini_models: str = ""
    dang_llm_gemini_preview_models_enabled: bool = False
    dang_llm_gemini_input_cost_microusd_per_1k: str = ""
    dang_llm_gemini_output_cost_microusd_per_1k: str = ""
    dang_llm_openai_base_url: str = ""
    dang_llm_openai_model: str = ""
    dang_llm_openai_api_key: SecretStr = SecretStr("")
    dang_llm_openai_input_cost_microusd_per_1k: str = ""
    dang_llm_openai_output_cost_microusd_per_1k: str = ""
    dang_llm_ollama_base_url: str = ""
    dang_llm_ollama_model: str = ""
    dang_llm_ollama_input_cost_microusd_per_1k: str = ""
    dang_llm_ollama_output_cost_microusd_per_1k: str = ""
    dang_llm_require_local: bool = False
    dang_llm_allow_cloud: bool = True
    dang_llm_preferred_providers: str = "gemini,ollama,openai"
    dang_llm_allowed_providers: str = ""

    dang_embedding_provider: str = "gemini"
    dang_embedding_base_url: str = ""
    dang_embedding_api_key: SecretStr = SecretStr("")
    dang_embedding_allow_insecure_http: bool = False
    dang_embedding_dimensions: int = 1024
    dang_embedding_batch_size: int = 16
    dang_tokenizer_json: str = ""
    dang_chunk_tokens: int = 700
    dang_chunk_overlap_tokens: int = 120
    dang_knowledge_max_upload_bytes: int = 10 * 1024 * 1024
    dang_knowledge_max_expanded_bytes: int = 50 * 1024 * 1024
    dang_clamav_host: str = ""
    dang_clamav_port: int = 3310
    dang_clamav_timeout_seconds: float = 15.0
    dang_ocr_timeout_seconds: float = 180.0
    dang_ocr_max_output_bytes: int = 100 * 1024 * 1024
    dang_ocr_max_pages: int = 50
    dang_ocr_dpi: int = 200
    dang_ocr_max_image_pixels: int = 20_000_000
    dang_ocr_engine: str = "ocrmypdf"
    dang_ocr_languages: str = "eng+fas+ara"
    dang_ocrmypdf_bin: str = "ocrmypdf"
    dang_tesseract_bin: str = "tesseract"
    dang_gemini_embedding_model: str = "gemini-embedding-2"
    dang_gemini_language_model: str = "gemini-3.8-flash"
    dang_reranker_base_url: str = ""
    dang_reranker_api_key: SecretStr = SecretStr("")
    dang_reranker_allow_insecure_http: bool = False
    dang_reranker_batch_size: int = 16
    dang_knowledge_worker_id: str = "dang-knowledge-worker"
    dang_knowledge_worker_lease_seconds: int = 600
    dang_knowledge_worker_heartbeat_seconds: float = 120.0
    dang_knowledge_worker_concurrency: int = 4
    dang_model_dir: str = "./models/bge-m3"
    dang_embedding_device: str = "cpu"
    dang_embedding_max_length: int = 1024
    dang_embedding_server_batch_size: int = 8
    dang_embedding_use_fp16: bool = True
    dang_embedding_bind: str = "127.0.0.1"
    dang_embedding_port: int = 8081

    google_cloud_project: str = ""
    google_cloud_model_catalog_location: str = "us-central1"
    google_play_package_name: str = ""
    google_play_service_account_json: SecretStr = SecretStr("")
    google_play_rtdn_audience: str = ""
    google_play_rtdn_service_account_email: str = ""
    apple_bundle_id: str = ""
    apple_app_apple_id: str = ""
    apple_app_store_environment: str = "Sandbox"
    apple_root_certificates_base64_json: str = ""
    apple_api_key_id: str = ""
    apple_issuer_id: str = ""
    apple_api_private_key: SecretStr = SecretStr("")
    google_cloud_region: str = ""
    dang_chirp3_region: str = ""
    dang_cloud_tts_region: str = ""
    dang_audio_stt_model: str = "gemini-3.8-flash"
    dang_audio_tts_model: str = "gemini-3.8-flash-tts"
    dang_audio_understanding_model: str = "gemini-3.8-flash"
    dang_audio_max_upload_bytes: int = 14 * 1024 * 1024
    dynamic_secrets: dict[str, SecretStr] = Field(default_factory=dict, exclude=True, repr=False)

    dang_harness_max_wall_time_seconds: int = 300
    dang_harness_max_steps: int = 12
    dang_harness_max_tool_calls: int = 20
    dang_harness_max_model_calls: int = 30
    dang_harness_max_total_tokens: int = 100_000
    dang_harness_max_cost_microusd: int = 5_000_000
    dang_harness_require_usage_metadata: bool = False
    dang_harness_require_cost_metadata: bool = False

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR, or CRITICAL")
        return normalized

    @field_validator(
        "dang_recovery_enabled",
        "dang_knowledge_enabled",
        "dang_agent_core_enabled",
        "dang_conversation_memory_enabled",
        mode="before",
    )
    @classmethod
    def preserve_legacy_opt_in_boolean_semantics(cls, value: object) -> object:
        if isinstance(value, str):
            return value.lower() == "true"
        return value

    @field_validator(
        "dang_operation_scheduler_interval_seconds",
        "dang_operation_scheduler_batch_size",
        "dang_knowledge_worker_interval_seconds",
        "dang_knowledge_worker_batch_size",
        "dang_knowledge_worker_standalone_batch_size",
        "dang_harness_max_wall_time_seconds",
        "dang_harness_max_steps",
        "dang_harness_max_tool_calls",
        "dang_harness_max_model_calls",
        "dang_harness_max_total_tokens",
        "dang_harness_max_cost_microusd",
        "dang_llm_max_output_tokens",
        "dang_embedding_dimensions",
        "dang_embedding_batch_size",
        "dang_chunk_tokens",
        "dang_chunk_overlap_tokens",
        "dang_knowledge_max_upload_bytes",
        "dang_knowledge_max_expanded_bytes",
        "dang_clamav_port",
        "dang_ocr_max_output_bytes",
        "dang_ocr_max_pages",
        "dang_ocr_dpi",
        "dang_ocr_max_image_pixels",
        "dang_reranker_batch_size",
        "dang_knowledge_worker_lease_seconds",
        "dang_knowledge_worker_concurrency",
        "dang_embedding_max_length",
        "dang_embedding_server_batch_size",
        "dang_embedding_port",
        "dang_audio_max_upload_bytes",
        "dang_chat_quota_requests_per_minute",
    )
    @classmethod
    def validate_bounded_runtime_limits(cls, value: int, info) -> int:
        bounds = {
            "dang_operation_scheduler_interval_seconds": (1, 300),
            "dang_operation_scheduler_batch_size": (1, 100),
            "dang_knowledge_worker_interval_seconds": (1, 300),
            "dang_knowledge_worker_batch_size": (1, 50),
            "dang_knowledge_worker_standalone_batch_size": (1, 10),
            "dang_harness_max_wall_time_seconds": (1, 3600),
            "dang_harness_max_steps": (1, 100),
            "dang_harness_max_tool_calls": (1, 200),
            "dang_harness_max_model_calls": (1, 300),
            "dang_harness_max_total_tokens": (1, 2_000_000),
            "dang_harness_max_cost_microusd": (1, 100_000_000),
            "dang_llm_max_output_tokens": (1, 65_536),
            "dang_embedding_dimensions": (1, 4096),
            "dang_embedding_batch_size": (1, 128),
            "dang_chunk_tokens": (1, 8192),
            "dang_chunk_overlap_tokens": (0, 8191),
            "dang_knowledge_max_upload_bytes": (1024, 100 * 1024 * 1024),
            "dang_knowledge_max_expanded_bytes": (1024, 500 * 1024 * 1024),
            "dang_clamav_port": (1, 65535),
            "dang_ocr_max_output_bytes": (1024, 500 * 1024 * 1024),
            "dang_ocr_max_pages": (1, 500),
            "dang_ocr_dpi": (100, 300),
            "dang_ocr_max_image_pixels": (1_000_000, 80_000_000),
            "dang_reranker_batch_size": (1, 32),
            "dang_knowledge_worker_lease_seconds": (30, 1800),
            "dang_knowledge_worker_concurrency": (1, 10),
            "dang_embedding_max_length": (1, 8192),
            "dang_embedding_server_batch_size": (1, 32),
            "dang_embedding_port": (1, 65535),
            "dang_audio_max_upload_bytes": (1024, 14 * 1024 * 1024),
            "dang_chat_quota_requests_per_minute": (1, 600),
        }
        minimum, maximum = bounds[info.field_name]
        if not minimum <= value <= maximum:
            raise ValueError(
                f"{info.field_name.upper()} must be between {minimum} and {maximum}"
            )
        return value

    @field_validator(
        "dang_clamav_timeout_seconds",
        "dang_ocr_timeout_seconds",
        "dang_knowledge_worker_heartbeat_seconds",
    )
    @classmethod
    def validate_knowledge_timeouts(cls, value: float, info) -> float:
        bounds = {
            "dang_clamav_timeout_seconds": (0.1, 120.0),
            "dang_ocr_timeout_seconds": (1.0, 900.0),
            "dang_knowledge_worker_heartbeat_seconds": (1.0, 600.0),
        }
        minimum, maximum = bounds[info.field_name]
        if not minimum <= value <= maximum:
            raise ValueError(
                f"{info.field_name.upper()} must be between {minimum} and {maximum}"
            )
        return value

    @field_validator("dang_knowledge_worker_poll_seconds")
    @classmethod
    def validate_knowledge_worker_poll_seconds(cls, value: float) -> float:
        if not 0.1 <= value <= 60:
            raise ValueError(
                "DANG_KNOWLEDGE_WORKER_POLL_SECONDS must be between 0.1 and 60"
            )
        return value

    @field_validator(
        "dang_audio_enabled",
        "dang_chat_allow_in_memory_quota",
        "dang_firebase_check_revoked",
        "dang_firebase_linked_session_required",
        "dang_celery_enabled",
        "dang_operation_worker_enabled",
        "dang_operation_scheduler_enabled",
        "dang_knowledge_worker_enabled",
        "dang_egress_policy_enforced",
        "dang_harness_require_usage_metadata",
        "dang_harness_require_cost_metadata",
        "dang_llm_gemini_preview_models_enabled",
        "dang_llm_require_local",
        "dang_llm_allow_cloud",
        "dang_embedding_allow_insecure_http",
        "dang_reranker_allow_insecure_http",
        "dang_embedding_use_fp16",
        mode="before",
    )
    @classmethod
    def validate_explicit_boolean_flags(cls, value: object) -> object:
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized not in {"true", "false"}:
                raise ValueError("Boolean settings must be exactly true or false")
            return normalized == "true"
        return value

    def get_dynamic_secret(self, name: str) -> str:
        """Return a configured server-side API/MCP secret by its allowlisted env name."""
        if not re.fullmatch(r"DANG_(?:API|MCP)_SECRET_[A-Z0-9_]{1,48}", name):
            raise ValueError("Dynamic secret name is outside the managed namespace")
        secret = self.dynamic_secrets.get(name)
        return secret.get_secret_value() if secret is not None else ""

    def validate_runtime_requirements(self, *, require_supabase: bool = True) -> None:
        """Validate requirements for the selected runtime without forcing unused services."""
        if require_supabase and (
            not self.supabase_url or not self.supabase_secret_key.get_secret_value()
        ):
            raise ValueError("SUPABASE_URL and SUPABASE_SECRET_KEY must be configured")
        if self.dang_firebase_linked_session_required and not self.dang_firebase_project_id.strip():
            raise ValueError("DANG_FIREBASE_LINKED_SESSION_REQUIRED requires DANG_FIREBASE_PROJECT_ID")
        if self.dang_celery_enabled and not self.dang_celery_broker_url.get_secret_value():
            raise ValueError("DANG_CELERY_ENABLED requires DANG_CELERY_BROKER_URL")
        if self.dang_recovery_enabled and not self.dang_recovery_webhook_key.get_secret_value():
            raise ValueError("DANG_RECOVERY_ENABLED requires DANG_RECOVERY_WEBHOOK_KEY")
        if self.dang_recovery_batch_limit < 1:
            raise ValueError("DANG_RECOVERY_BATCH_LIMIT must be positive")
        if self.dang_recovery_max_concurrency < 1:
            raise ValueError("DANG_RECOVERY_MAX_CONCURRENCY must be positive")
        if not 1 <= self.dang_operation_scheduler_interval_seconds <= 300:
            raise ValueError("DANG_OPERATION_SCHEDULER_INTERVAL_SECONDS must be between 1 and 300")
        if not 1 <= self.dang_operation_scheduler_batch_size <= 100:
            raise ValueError("DANG_OPERATION_SCHEDULER_BATCH_SIZE must be between 1 and 100")


def get_settings() -> Settings:
    """Read a fresh validated snapshot, including explicitly namespaced tool secrets."""
    settings = Settings()
    dynamic_secrets = {
        name: SecretStr(value)
        for name, value in os.environ.items()
        if re.fullmatch(r"DANG_(?:API|MCP)_SECRET_[A-Z0-9_]{1,48}", name)
    }
    return settings.model_copy(update={"dynamic_secrets": dynamic_secrets})
