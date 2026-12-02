"""Request schemas for authenticated Agent execution."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AgentRunBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    organization_id: UUID
    message: str = Field(min_length=1, max_length=8000)
    language: str = Field(default="en", min_length=2, max_length=20)
    conversation_id: UUID | None = None
    request_id: UUID | None = None
