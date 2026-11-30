from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from dang.tools.contracts import ExecutorResult


def test_executor_result_accepts_success_with_object_payload():
    result = ExecutorResult(
        status="succeeded",
        result={"record_id": "rec-1"},
        execution_id="local-123",
    )

    assert result.status == "succeeded"
    assert result.result == {"record_id": "rec-1"}
    assert result.execution_id == "local-123"


def test_executor_result_accepts_async_acceptance_without_terminal_payload():
    result = ExecutorResult(status="accepted", execution_id="job-123")

    assert result.status == "accepted"
    assert result.result is None
    assert result.error_code is None


def test_executor_result_requires_success_payload():
    with pytest.raises(ValidationError, match="must include a result object"):
        ExecutorResult(status="succeeded")


def test_executor_result_requires_stable_failure_code():
    with pytest.raises(ValidationError, match="stable error code"):
        ExecutorResult(status="failed", message="failed")


def test_executor_result_rejects_conflicting_outcomes_and_unknown_fields():
    with pytest.raises(ValidationError, match="cannot include a success result"):
        ExecutorResult(status="failed", error_code="FAILED", result={"done": True})

    with pytest.raises(ValidationError, match="cannot claim a terminal outcome"):
        ExecutorResult(status="accepted", result={"done": True})

    with pytest.raises(ValidationError):
        ExecutorResult(status="succeeded", result={}, provider_private_data="unexpected")


def test_executor_result_normalizes_legacy_attribute_objects():
    legacy = SimpleNamespace(
        status="succeeded",
        result={"count": 2},
        execution_id="legacy-exec-1",
        error_code=None,
        message=None,
    )

    result = ExecutorResult.model_validate(legacy)

    assert result.status == "succeeded"
    assert result.result == {"count": 2}
    assert result.execution_id == "legacy-exec-1"
