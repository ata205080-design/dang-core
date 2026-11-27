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
