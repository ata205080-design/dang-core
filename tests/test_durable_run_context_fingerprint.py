from __future__ import annotations

import pytest

from dang.core.durable_run import request_fingerprint


def _fingerprint(**overrides: str) -> str:
    values = {
        "user_request": "Summarize the stock position",
        "language": "fa",
        "data_classification": "internal",
        "knowledge_context": "Warehouse A: 14 units",
        "conversation_context": "The user means the north warehouse",
    }
    values.update(overrides)
    return request_fingerprint(**values)


@pytest.mark.parametrize(
    ("field", "changed_value"),
    [
        ("user_request", "Delete the stock records"),
        ("language", "en"),
        ("data_classification", "confidential"),
        ("knowledge_context", "Warehouse A: 0 units"),
        ("conversation_context", "The user means the south warehouse"),
    ],
)
def test_fingerprint_changes_when_any_execution_context_changes(
    field: str, changed_value: str
) -> None:
    baseline = _fingerprint()
    assert _fingerprint(**{field: changed_value}) != baseline


@pytest.mark.parametrize(
    ("field", "invalid_value"),
    [
        ("knowledge_context", None),
        ("knowledge_context", 123),
        ("conversation_context", None),
        ("conversation_context", []),
    ],
)
def test_fingerprint_rejects_non_string_context(
    field: str, invalid_value: object
) -> None:
    with pytest.raises(ValueError, match="context must be a string"):
        request_fingerprint(
            user_request="Check inventory",
            language="en",
            data_classification="internal",
            **{field: invalid_value},
        )


def test_fingerprint_never_contains_raw_prompt_or_context() -> None:
    fingerprint = _fingerprint()
    assert fingerprint.startswith("sha256:v1:")
    assert "Summarize the stock position" not in fingerprint
    assert "Warehouse A" not in fingerprint
    assert "north warehouse" not in fingerprint
