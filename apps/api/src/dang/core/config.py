from __future__ import annotations

from functools import lru_cache
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Validated environment settings for the existing DANG API runtime.

    Loading is explicit: importing this module never reads the environment.
    The initial inventory covers settings currently read by the FastAPI
    application factory. Additional package-level settings are added only
    after their consumers have been audited.
    """

    model_config = SettingsConfigDict(
        case_sensitive=True,
        extra="ignore",
        validate_default=True,
    )

    supabase_url: str = ""
    supabase_secret_key: SecretStr = SecretStr("")

    dang_recovery_enabled: bool = False
    dang_recovery_webhook_key: SecretStr = SecretStr("")
    n8n_api_base_url: str = ""
    n8n_api_key: SecretStr = SecretStr("")
    dang_recovery_batch_limit: int = 25
    dang_recovery_max_concurrency: int = 4
    dang_recovery_worker_id: str = ""

    dang_knowledge_enabled: bool = False
    dang_audio_enabled: bool = False
    dang_agent_core_enabled: bool = False
    dang_conversation_memory_enabled: bool = False
    dang_operation_scheduler_enabled: bool = False
    dang_knowledge_worker_enabled: bool = False
    dang_operation_worker_webhook_key: SecretStr = SecretStr("")

    dang_egress_policy_enforced: bool = False
    dang_egress_proxy_url: str = ""

    def validate_runtime_requirements(self) -> None:
        """Validate only requirements activated by the selected runtime flags."""
        if not self.supabase_url or not self.supabase_secret_key.get_secret_value():
            raise ValueError("SUPABASE_URL and SUPABASE_SECRET_KEY must be configured")
        if self.dang_recovery_enabled:
            required = {
                "N8N_API_BASE_URL": self.n8n_api_base_url,
                "N8N_API_KEY": self.n8n_api_key.get_secret_value(),
                "DANG_RECOVERY_WEBHOOK_KEY": self.dang_recovery_webhook_key.get_secret_value(),
            }
            missing = [name for name, value in required.items() if not value]
            if missing:
                raise ValueError(
                    "DANG_RECOVERY_ENABLED requires: " + ", ".join(missing)
                )
        if self.dang_recovery_batch_limit < 1:
            raise ValueError("DANG_RECOVERY_BATCH_LIMIT must be positive")
        if self.dang_recovery_max_concurrency < 1:
            raise ValueError("DANG_RECOVERY_MAX_CONCURRENCY must be positive")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process settings snapshot; callers decide when to load it."""
    return Settings()
