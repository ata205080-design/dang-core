"""Environment configuration owned by the optional n8n integration."""
from __future__ import annotations

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class N8nIntegrationSettings(BaseSettings):
    """Settings for n8n only; none are required by the DANG core runtime."""

    model_config = SettingsConfigDict(
        case_sensitive=False,
        extra="ignore",
        validate_default=True,
    )

    webhook_url: str = Field(default="", validation_alias="DANG_N8N_WEBHOOK_URL")
    shared_secret: SecretStr = Field(
        default=SecretStr(""),
        validation_alias="DANG_N8N_SHARED_SECRET",
    )
