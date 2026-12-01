import pytest
from pydantic import ValidationError

from dang.tools.contracts import ToolExecutionRequest


def test_tool_execution_request_rejects_nan_and_infinity() -> None:
    for value in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValidationError, match="finite JSON values"):
            ToolExecutionRequest(
                tool_id="inventory.read",
                tool_version="1.0.0",
                arguments={"quantity": value},
                idempotency_key="strict-json-input-0001",
            )


def test_tool_execution_request_accepts_finite_nested_json_values() -> None:
    request = ToolExecutionRequest(
        tool_id="inventory.read",
        tool_version="1.0.0",
        arguments={"quantity": 3.5, "filters": ["active", {"warehouse": "WH-1"}]},
        idempotency_key="strict-json-input-0002",
    )

    assert request.arguments["quantity"] == 3.5


def _tool_definition(input_schema):
    from dang.tools.contracts import RiskLevel, ToolDefinition

    return ToolDefinition(
        tool_id="inventory.read",
        version="1.0.0",
        description="Read inventory",
        allowed_roles={"operator"},
        risk_level=RiskLevel.LOW,
        workflow_id="wf-inventory-read",
        input_schema=input_schema,
    )


def test_tool_definition_uses_provider_neutral_local_execution_without_workflow_id():
    from dang.tools.contracts import RiskLevel, ToolDefinition

    definition = ToolDefinition(
        tool_id="inventory.read",
        version="1.0.0",
        description="Read inventory",
        allowed_roles={"operator"},
        risk_level=RiskLevel.LOW,
        execution_provider="local",
        execution_target_ref="local:inventory",
        input_schema={"type": "object", "additionalProperties": False},
    )

    assert definition.workflow_id is None


def test_tool_definition_requires_target_reference_for_remote_python_adapters():
    from dang.tools.contracts import RiskLevel, ToolDefinition

    with pytest.raises(ValidationError, match="execution_target_ref"):
        ToolDefinition(
            tool_id="inventory.read",
            version="1.0.0",
            description="Read inventory",
            allowed_roles={"operator"},
            risk_level=RiskLevel.LOW,
            execution_provider="api",
            input_schema={"type": "object", "additionalProperties": False},
        )


def test_tool_definition_rejects_unknown_execution_provider():
    from dang.tools.contracts import RiskLevel, ToolDefinition

    with pytest.raises(ValidationError, match="execution_provider"):
        ToolDefinition(
            tool_id="inventory.read",
            version="1.0.0",
            description="Read inventory",
            allowed_roles={"operator"},
            risk_level=RiskLevel.LOW,
            execution_provider="shell",
            workflow_id="wf-inventory-read",
            input_schema={"type": "object", "additionalProperties": False},
        )


def test_tool_definition_rejects_open_nested_object_schemas():
    with pytest.raises(
        ValidationError,
        match="must set additionalProperties to false",
    ):
        _tool_definition(
            {
                "type": "object",
                "properties": {
                    "filters": {
                        "type": "object",
                        "properties": {"warehouse": {"type": "string"}},
                    }
                },
                "additionalProperties": False,
            }
        )


def test_tool_definition_accepts_closed_nested_object_schemas():
    definition = _tool_definition(
        {
            "type": "object",
            "properties": {
                "filters": {
                    "type": "object",
                    "properties": {"warehouse": {"type": "string"}},
                    "additionalProperties": False,
                }
            },
            "additionalProperties": False,
        }
    )
    assert definition.input_schema["properties"]["filters"]["additionalProperties"] is False


def test_tool_definition_rejects_invalid_json_schema():
    with pytest.raises(ValidationError, match="valid JSON Schema"):
        _tool_definition(
            {
                "type": "object",
                "properties": {"quantity": {"type": "not-a-json-schema-type"}},
                "additionalProperties": False,
            }
        )


def test_tool_definition_rejects_external_schema_references():
    with pytest.raises(ValidationError, match="External JSON Schema references"):
        _tool_definition(
            {
                "type": "object",
                "properties": {"value": {"$ref": "https://example.com/schema.json"}},
                "additionalProperties": False,
            }
        )


def test_tool_definition_rejects_open_nested_output_schema():
    from dang.tools.contracts import RiskLevel, ToolDefinition

    with pytest.raises(ValidationError, match="must set additionalProperties to false"):
        ToolDefinition(
            tool_id="inventory.read",
            version="1.0.0",
            description="Read inventory",
            allowed_roles={"operator"},
            risk_level=RiskLevel.LOW,
            workflow_id="wf-inventory-read",
            input_schema={"type": "object", "additionalProperties": False},
            output_schema={
                "type": "object",
                "properties": {
                    "metadata": {
                        "type": "object",
                        "properties": {"source": {"type": "string"}},
                    }
                },
                "additionalProperties": False,
            },
        )
