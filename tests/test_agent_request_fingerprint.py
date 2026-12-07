from dang.core.request_fingerprint import (
    FINGERPRINT_VERSION,
    canonical_agent_request_fingerprint,
)


def test_agent_request_fingerprint_is_deterministic_and_versioned():
    first = canonical_agent_request_fingerprint(
        user_request="  Find stock  ",
        language="EN",
        data_classification="internal",
        knowledge_context="warehouse context",
        conversation_context="previous turn",
    )
    second = canonical_agent_request_fingerprint(
        user_request="  Find stock  ",
        language="en",
        data_classification="internal",
        knowledge_context="warehouse context",
        conversation_context="previous turn",
    )
    assert first == second
    assert first[0] == FINGERPRINT_VERSION
    assert len(first[1]) == 64
    assert first[1] == first[1].lower()


def test_agent_request_fingerprint_changes_when_any_execution_context_changes():
    base = {
        "user_request": "Find stock",
        "language": "en",
        "data_classification": "internal",
        "knowledge_context": "warehouse A",
        "conversation_context": "last turn",
    }
    original = canonical_agent_request_fingerprint(**base)
    for field, value in (
        ("user_request", "Find orders"),
        ("language", "fa"),
        ("data_classification", "confidential"),
        ("knowledge_context", "warehouse B"),
        ("conversation_context", "another turn"),
    ):
        changed = {**base, field: value}
        assert canonical_agent_request_fingerprint(**changed) != original


def test_agent_request_fingerprint_rejects_invalid_or_oversized_inputs():
    import pytest

    with pytest.raises(ValueError, match="user_request"):
        canonical_agent_request_fingerprint(
            user_request="", language="en", data_classification="internal"
        )
    with pytest.raises(ValueError, match="language"):
        canonical_agent_request_fingerprint(
            user_request="Find stock", language="x", data_classification="internal"
        )
    with pytest.raises(ValueError, match="classification"):
        canonical_agent_request_fingerprint(
            user_request="Find stock", language="en", data_classification="unknown"
        )
    with pytest.raises(ValueError, match="classification"):
        canonical_agent_request_fingerprint(
            user_request="Find stock", language="en", data_classification=[]
        )
    with pytest.raises(ValueError, match="language"):
        canonical_agent_request_fingerprint(
            user_request="Find stock", language="  ", data_classification="internal"
        )
    with pytest.raises(ValueError, match="knowledge_context"):
        canonical_agent_request_fingerprint(
            user_request="Find stock",
            language="en",
            data_classification="internal",
            knowledge_context="x" * 32_001,
        )
