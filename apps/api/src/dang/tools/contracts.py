from __future__ import annotations

import json
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from jsonschema.exceptions import SchemaError
from jsonschema.validators import validator_for
from pydantic import BaseModel, ConfigDict, Field, field_validator


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class ExternalExecutionUncertain(RuntimeError):
    """The remote side effect may have started, but its outcome was not confirmed."""

    def __init__(
        self,
        message: str = "External execution outcome is uncertain",
        *,
        code: str = "EXTERNAL_EXECUTION_UNCERTAIN",
    ) -> None:
        super().__init__(message)
        self.code = code


class ExecutionStatus(StrEnum):
    ACCEPTED = "accepted"
    AWAITING_APPROVAL = "awaiting_approval"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REJECTED = "rejected"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _validate_closed_object_schema(value: dict[str, Any], schema_name: str) -> dict[str, Any]:
    if value.get("type") != "object":
        raise ValueError(f"Tool {schema_name} must define a JSON object")
    try:
        validator_for(value).check_schema(value)
    except SchemaError as exc:
        raise ValueError(f"Tool {schema_name} must be a valid JSON Schema") from exc

    def validate_closed_objects(node: Any, path: str = "$") -> None:
        if isinstance(node, dict):
            schema_type = node.get("type")
            is_object_schema = (
                schema_type == "object"
                or (isinstance(schema_type, list) and "object" in schema_type)
                or any(
                    key in node
                    for key in (
                        "properties",
                        "patternProperties",
                        "required",
                        "dependentSchemas",
                        "additionalProperties",
                        "minProperties",
                        "maxProperties",
                        "propertyNames",
                        "dependentRequired",
                        "dependencies",
                    )
                )
            )
            if is_object_schema and node.get("additionalProperties") is not False:
                raise ValueError(
                    f"Every object schema in tool {schema_name} must set "
                    f"additionalProperties to false (at {path})"
                )
            for key, child in node.items():
                if (
                    key in {"$ref", "$dynamicRef"}
                    and isinstance(child, str)
                    and not child.startswith("#")
                ):
                    raise ValueError("External JSON Schema references are not allowed")
                validate_closed_objects(child, f"{path}/{key}")
        elif isinstance(node, list):
            for index, child in enumerate(node):
                validate_closed_objects(child, f"{path}/{index}")

    validate_closed_objects(value)
    return value


class ToolDefinition(StrictModel):
    tool_id: str = Field(min_length=3, max_length=128, pattern=r"^[a-z][a-z0-9_.-]+$")
    version: str = Field(min_length=1, max_length=32)
    description: str = Field(min_length=1, max_length=2000)
    organization_id: UUID | None = None
    enabled: bool = True
    allowed_roles: set[str] = Field(min_length=1)
    risk_level: RiskLevel
    approval_required: bool = False
    workflow_id: str = Field(min_length=1, max_length=128)
    registry_record_id: UUID | None = None
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: int = Field(default=30, ge=1, le=300)

    @field_validator("input_schema")
    @classmethod
    def validate_input_schema(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _validate_closed_object_schema(value, "input_schema")

    @field_validator("output_schema")
    @classmethod
    def validate_output_schema(cls, value: dict[str, Any]) -> dict[str, Any]:
        if not value:
            return value
        return _validate_closed_object_schema(value, "output_schema")


class TrustedExecutionContext(StrictModel):
    """Created by the authenticated core; never populated from model output."""

    request_id: UUID
    trace_id: UUID
    organization_id: UUID
    user_id: UUID
    role: str
    permissions: set[str] = Field(default_factory=set)


class ToolExecutionRequest(StrictModel):
    tool_id: str
    tool_version: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str = Field(
        min_length=16,
        max_length=128,
        pattern=r"^[A-Za-z0-9:_-]{16,128}$",
    )
    approval_id: UUID | None = None

    @field_validator("arguments")
    @classmethod
    def validate_json_arguments(cls, value: dict[str, Any]) -> dict[str, Any]:
        try:
            json.dumps(value, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError("Tool arguments must contain finite JSON values") from exc
        return value


class ToolExecutionResult(StrictModel):
    request_id: UUID
    status: ExecutionStatus
    result: dict[str, Any] | None = None
    error_code: str | None = None
    message: str | None = None
    workflow_execution_id: str | None = None
    approval_id: UUID | None = None
    completed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
