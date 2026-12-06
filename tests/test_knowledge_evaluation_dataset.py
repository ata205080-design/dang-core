import json
from uuid import uuid4

import pytest

from dang.knowledge.evaluation_dataset import load_reviewed_gold_set_jsonl


def record(**overrides):
    value = {
        "case_id": "case-001",
        "organization_id": str(uuid4()),
        "query": "سیاست مرخصی چیست؟",
        "language": "fa",
        "relevant_chunk_ids": [str(uuid4())],
        "source_document_ids": [str(uuid4())],
        "reviewer": "reviewer@example.test",
        "reviewed_at": "2026-12-06T10:00:00+03:30",
        "approved": True,
    }
    value.update(overrides)
    return value


def line(value):
    return json.dumps(value, ensure_ascii=False)


def test_loads_reviewer_approved_multilingual_case_and_adapts_to_evaluator():
    source = record()
    cases = load_reviewed_gold_set_jsonl(line(source))

    assert len(cases) == 1
    case = cases[0]
    assert case.query == "سیاست مرخصی چیست؟"
    assert case.language == "fa"
    assert case.reviewer == "reviewer@example.test"
    assert case.reviewed_at.utcoffset() is not None
    adapted = case.to_retrieval_case()
    assert adapted.organization_id == case.organization_id
    assert adapted.relevant_chunk_ids == case.relevant_chunk_ids


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"approved": False}, "not reviewer-approved"),
        ({"query": " "}, "query"),
        ({"relevant_chunk_ids": []}, "no relevant chunk"),
        ({"source_document_ids": []}, "no source document"),
        ({"reviewed_at": "2026-12-06T10:00:00"}, "timezone"),
        ({"reviewer": ""}, "reviewer"),
    ],
)
def test_rejects_unapproved_or_incomplete_ground_truth(overrides, message):
    with pytest.raises(ValueError, match=message):
        load_reviewed_gold_set_jsonl(line(record(**overrides)))


def test_rejects_duplicate_case_ids_and_duplicate_relevance_ids():
    first = record()
    second = record(case_id=first["case_id"])
    with pytest.raises(ValueError, match="Duplicate gold set case_id"):
        load_reviewed_gold_set_jsonl("\n".join((line(first), line(second))))

    duplicated = record(
        relevant_chunk_ids=[
            first["relevant_chunk_ids"][0],
            first["relevant_chunk_ids"][0],
        ]
    )
    with pytest.raises(ValueError, match="line 1: relevant_chunk_ids must not contain duplicate UUIDs"):
        load_reviewed_gold_set_jsonl(line(duplicated))


@pytest.mark.parametrize("content", ["", "  \n", "{bad json}", "[]"])
def test_rejects_empty_malformed_or_non_object_gold_sets(content):
    with pytest.raises((TypeError, ValueError)):
        load_reviewed_gold_set_jsonl(content)


def test_rejects_missing_required_fields_and_invalid_uuids():
    missing = record()
    del missing["reviewer"]
    with pytest.raises(ValueError, match="missing fields"):
        load_reviewed_gold_set_jsonl(line(missing))

    invalid = record(organization_id="not-a-uuid")
    with pytest.raises(ValueError, match="Invalid typed field"):
        load_reviewed_gold_set_jsonl(line(invalid))


def test_rejects_duplicate_json_object_keys():
    valid = line(record())
    duplicated = valid[:-1] + ',"approved":false}'
    with pytest.raises(ValueError, match="Duplicate JSON field: approved"):
        load_reviewed_gold_set_jsonl(duplicated)


def test_rejects_unknown_fields_to_catch_schema_typos():
    with pytest.raises(ValueError, match="unexpected fields: languge"):
        load_reviewed_gold_set_jsonl(line(record(languge="fa")))
