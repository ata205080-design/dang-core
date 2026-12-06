import asyncio
from uuid import uuid4

import pytest

from dang.core.harness_runtime import (
    HarnessContextManager,
    HarnessErrorKind,
    HarnessErrorClassification,
    HarnessEvent,
    HarnessEventType,
    ToolExecutionSandbox,
    ToolSandboxLimits,
    SandboxViolation,
    classify_harness_error,
    emit_harness_event,
)


def valid_payload():
    return {
        "contract_version": "1.2",
        "request_id": str(uuid4()),
        "trace_id": str(uuid4()),
        "organization_id": str(uuid4()),
        "actor": {"user_id": str(uuid4()), "role": "manager"},
        "tool": {
            "tool_id": "inventory.read",
            "version": "1.0",
            "execution_provider": "api",
            "execution_target_ref": "inventory-v1",
        },
        "input": {"sku": "A-1"},
        "execution": {"idempotency_key": "i" * 64, "approval_id": None},
    }


def test_sandbox_accepts_trusted_bounded_dispatch_envelope():
    sandbox = ToolExecutionSandbox()
    sandbox.validate_request(valid_payload())


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda p: p["tool"].update(execution_provider="shell"), "SANDBOX_PROVIDER_NOT_ALLOWED"),
        (lambda p: p.pop("organization_id"), "SANDBOX_TRUSTED_IDENTITY_INVALID"),
        (lambda p: p["tool"].update(tool_id="Invalid ID"), "SANDBOX_TOOL_ID_INVALID"),
        (lambda p: p["execution"].update(idempotency_key="short"), "SANDBOX_IDEMPOTENCY_KEY_INVALID"),
    ],
)
def test_sandbox_rejects_invalid_dispatch_envelopes(mutate, code):
    payload = valid_payload()
    mutate(payload)
    with pytest.raises(SandboxViolation, match=code):
        ToolExecutionSandbox().validate_request(payload)


def test_sandbox_enforces_request_and_response_byte_limits():
    sandbox = ToolExecutionSandbox(
        ToolSandboxLimits(max_request_bytes=1024, max_response_bytes=1024)
    )
    payload = valid_payload()
    payload["input"]["blob"] = "x" * 2000
    with pytest.raises(SandboxViolation, match="SANDBOX_REQUEST_TOO_LARGE"):
        sandbox.validate_request(payload)
    with pytest.raises(SandboxViolation, match="SANDBOX_RESPONSE_TOO_LARGE"):
        sandbox.validate_response({"data": "x" * 2000})


def test_context_manager_preserves_knowledge_and_keeps_recent_conversation():
    manager = HarnessContextManager(
        max_knowledge_chars=8,
        max_conversation_chars=7,
        max_total_chars=15,
    )
    result = manager.bound(
        knowledge="KNOWLEDGE-LONG",
        conversation="old\nrecent-message",
    )
    assert result.knowledge == "KNOWLEDG"
    assert result.conversation == "message"
    assert result.knowledge_truncated is True
    assert result.conversation_truncated is True
    assert result.total_chars <= 16


def test_context_manager_rejects_invalid_budget():
    with pytest.raises(ValueError, match="positive"):
        HarnessContextManager(max_knowledge_chars=0)


def test_error_management_never_retries_ambiguous_side_effects():
    unknown = classify_harness_error(TimeoutError(), side_effect_started=True)
    assert unknown == HarnessErrorClassification(
        HarnessErrorKind.UNKNOWN_OUTCOME,
        "HARNESS_EXTERNAL_OUTCOME_UNKNOWN",
        False,
    )
    safe = classify_harness_error(TimeoutError(), side_effect_started=False)
    assert safe.kind == HarnessErrorKind.TRANSIENT
    assert safe.retryable is True


def test_error_management_classifies_validation_and_policy_failures():
    assert classify_harness_error(ValueError()).kind == HarnessErrorKind.VALIDATION
    assert classify_harness_error(PermissionError()).kind == HarnessErrorKind.POLICY


def test_observability_event_contains_metadata_only_and_sink_failures_are_isolated():
    event = HarnessEvent(
        event_type=HarnessEventType.RUN_STARTED,
        run_id=uuid4(),
        organization_id=uuid4(),
        actor_id=uuid4(),
        trace_id=uuid4(),
        state="created",
        version=0,
    )
    assert "prompt" not in event.model_dump()
    assert "arguments" not in event.model_dump()

    class BrokenSink:
        def emit(self, event):
            raise RuntimeError("sink unavailable")

    emit_harness_event(BrokenSink(), event)


def test_error_management_preserves_task_cancellation():
    with pytest.raises(asyncio.CancelledError):
        classify_harness_error(asyncio.CancelledError())
