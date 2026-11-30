from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "DANG Core API"
    app_env: str = "development"
    api_prefix: str = "/api/v1"
    dang_internal_api_key: str = Field(default="", repr=False)
    webhook_signing_secret: str = Field(default="", repr=False)
    webhook_allowed_clock_skew_seconds: int = 300
    webhook_max_body_bytes: int = 1_048_576
    integration_allowed_hosts: str = ""
    http_timeout_seconds: float = 20.0
    scheduler_enabled: bool = False
    scheduler_timezone: str = "UTC"

    @property
    def allowed_integration_hosts(self) -> frozenset[str]:
        return frozenset(
            host.strip().lower()
            for host in self.integration_allowed_hosts.split(",")
            if host.strip()
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
