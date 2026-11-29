from uuid import uuid4

import pytest

from dang.core.run_identity import build_agent_run_fingerprint


def _inputs():
    return {
        "organization_id": uuid4(),
        "user_id": uuid4(),
        "request_id": uuid4(),
        "message": "گزارش موجودی انبار را تهیه کن",
        "language": "fa",
        "conversation_id": uuid4(),
    }


def test_fingerprint_is_stable_for_identical_run_envelope():
    values = _inputs()
    first = build_agent_run_fingerprint(**values)
    second = build_agent_run_fingerprint(**values)
    assert first == second
    assert len(first) == 64


@pytest.mark.parametrize(
    "changed_field",
    ["organization_id", "user_id", "request_id", "message", "language", "conversation_id"],
)
def test_fingerprint_changes_when_any_identity_or_input_field_changes(changed_field):
    values = _inputs()
    original = build_agent_run_fingerprint(**values)
    changed = dict(values)
    if changed_field in {"organization_id", "user_id", "request_id", "conversation_id"}:
        changed[changed_field] = uuid4()
    elif changed_field == "message":
        changed[changed_field] += "!"
    else:
        changed[changed_field] = "en"
    assert build_agent_run_fingerprint(**changed) != original


def test_fingerprint_preserves_unicode_and_exact_message_content():
    values = _inputs()
    first = build_agent_run_fingerprint(**values)
    values["message"] = values["message"] + " "
    assert build_agent_run_fingerprint(**values) != first


@pytest.mark.parametrize("field,value", [("message", "  "), ("language", "")])
def test_fingerprint_rejects_empty_required_fields(field, value):
    values = _inputs()
    values[field] = value
    with pytest.raises(ValueError):
        build_agent_run_fingerprint(**values)
