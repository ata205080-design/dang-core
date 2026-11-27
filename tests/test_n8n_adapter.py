from __future__ import annotations

import pytest
from pydantic import ValidationError

from dang.tools.adapters.n8n import N8nAdapter, N8nResult


SECRET = "test-shared-secret-with-at-least-32-bytes"


def test_n8n_adapter_requires_https_and_strong_secret() -> None:
    with pytest.raises(ValueError, match="HTTPS"):
        N8nAdapter(webhook_url="http://n8n.example/webhook/dang", shared_secret=SECRET)

    with pytest.raises(ValueError, match="32 characters"):
        N8nAdapter(webhook_url="https://n8n.example/webhook/dang", shared_secret="short")


def test_n8n_adapter_rejects_invalid_timeout() -> None:
    with pytest.raises(ValueError, match="between 1 and 300"):
        N8nAdapter(
            webhook_url="https://n8n.example/webhook/dang",
            shared_secret=SECRET,
            timeout_seconds=0,
        )


def test_n8n_result_accepts_only_valid_async_acceptance() -> None:
    result = N8nResult(status="accepted", execution_id="exec-123")
    assert result.status == "accepted"
    assert result.result is None


def test_n8n_result_requires_payload_for_success() -> None:
    with pytest.raises(ValidationError, match="must include a result object"):
        N8nResult(status="succeeded")


def test_n8n_result_requires_stable_error_code_for_failure() -> None:
    with pytest.raises(ValidationError, match="stable error code"):
        N8nResult(status="failed", message="failed")

    result = N8nResult(status="failed", error_code="WORKFLOW_FAILED")
    assert result.status == "failed"


def test_n8n_result_rejects_conflicting_or_unknown_outcomes() -> None:
    with pytest.raises(ValidationError, match="cannot include a success result"):
        N8nResult(status="failed", error_code="FAILED", result={"deleted": True})

    with pytest.raises(ValidationError, match="cannot claim a terminal outcome"):
        N8nResult(status="accepted", result={"done": True})

    with pytest.raises(ValidationError):
        N8nResult(status="completed")
