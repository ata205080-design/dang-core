from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from dang.tools.contracts import ToolExecutionRequest


class AgentRunBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    organization_id: UUID
    message: str = Field(min_length=1, max_length=8000)
    language: str = Field(default="en", min_length=2, max_length=20)
    conversation_id: UUID | None = None
    request_id: UUID | None = None


class OperationAcceptBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    request_id: UUID | None = None
    request: ToolExecutionRequest


class OperationResolveBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    organization_id: UUID
    resolution: Literal["succeeded", "final_failure", "cancelled"]
    reason: str = Field(min_length=1, max_length=1000)
    result: dict | None = None
