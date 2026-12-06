import json
from uuid import UUID, uuid4

import pytest

from dang.knowledge.answer_quality_dataset import load_reviewed_answer_quality_jsonl


def record(**overrides):
    value = {
        "case_id": "case-001",
        "organization_id": str(uuid4()),
        "answerability": "answerable",
        "expected_key_facts": ["The policy grants 20 days."],
        "reference_answer": None,
        "source_document_ids": [str(uuid4())],
        "source_chunk_ids": [str(uuid4())],
        "reviewer": "reviewer-01",
        "reviewed_at": "2026-12-06T10:00:00+03:30",
        "approved": True,
    }
    value.update(overrides)
    return value


def line(value):
    return json.dumps(value, ensure_ascii=False)


def test_loads_reviewed_answerable_case_and_preserves_expected_facts():
    source = record()
    cases = load_reviewed_answer_quality_jsonl(line(source))
    assert len(cases) == 1
    assert cases[0].case_id == "case-001"
    assert cases[0].organization_id == UUID(source["organization_id"])
    assert cases[0].answerability == "answerable"
    assert cases[0].expected_key_facts == ("The policy grants 20 days.",)
    assert cases[0].reviewed_at.utcoffset() is not None


def test_loads_unanswerable_case_without_fabricated_reference_answer():
    cases = load_reviewed_answer_quality_jsonl(
        line(record(answerability="unanswerable", expected_key_facts=[], reference_answer=None))
    )
    assert cases[0].answerability == "unanswerable"
    assert cases[0].expected_key_facts == ()
    assert cases[0].reference_answer is None


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"approved": False}, "not reviewer-approved"),
        ({"organization_id": "not-a-uuid"}, "Invalid organization_id"),
        ({"answerability": "unknown"}, "invalid answerability"),
        ({"expected_key_facts": [], "reference_answer": None}, "require key facts"),
        ({"answerability": "unanswerable", "expected_key_facts": ["invented"]}, "cannot contain"),
        ({"source_document_ids": []}, "no source document"),
        ({"reviewed_at": "2026-12-06T10:00:00"}, "timezone"),
        ({"reviewer": " "}, "reviewer"),
    ],
)
def test_rejects_unreviewed_or_inconsistent_labels(overrides, message):
    with pytest.raises(ValueError, match=message):
        load_reviewed_answer_quality_jsonl(line(record(**overrides)))


def test_rejects_duplicate_case_ids_and_duplicate_json_keys():
    first = record()
    second = record(case_id=first["case_id"])
    with pytest.raises(ValueError, match="Duplicate answer-quality case_id"):
        load_reviewed_answer_quality_jsonl("\n".join((line(first), line(second))))

    duplicated_key = line(first)[:-1] + ',"approved":false}'
    with pytest.raises(ValueError, match="Invalid answer-quality JSON"):
        load_reviewed_answer_quality_jsonl(duplicated_key)


def test_rejects_invalid_uuid_and_empty_input():
    with pytest.raises(ValueError, match="Invalid typed answer-quality field"):
        load_reviewed_answer_quality_jsonl(line(record(source_document_ids=["not-a-uuid"])))
    with pytest.raises(ValueError, match="at least one case"):
        load_reviewed_answer_quality_jsonl("  \n")
