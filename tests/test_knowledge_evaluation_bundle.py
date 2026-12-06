from datetime import UTC, datetime
from uuid import uuid4

import pytest

from dang.knowledge.answer_quality_dataset import ReviewedAnswerQualityCase
from dang.knowledge.evaluation_bundle import validate_linked_evaluation_datasets
from dang.knowledge.evaluation_dataset import ReviewedGoldSetCase


def retrieval_case(case_id: str) -> ReviewedGoldSetCase:
    return ReviewedGoldSetCase(
        case_id=case_id,
        organization_id=uuid4(),
        query="سیاست مرخصی چیست؟",
        language="fa",
        relevant_chunk_ids=frozenset({uuid4()}),
        source_document_ids=frozenset({uuid4()}),
        reviewer="reviewer-01",
        reviewed_at=datetime.now(UTC),
    )


def answer_case(case_id: str, organization_id=None) -> ReviewedAnswerQualityCase:
    return ReviewedAnswerQualityCase(
        case_id=case_id,
        organization_id=organization_id or uuid4(),
        answerability="answerable",
        expected_key_facts=("The policy grants 20 days.",),
        reference_answer=None,
        source_document_ids=frozenset({uuid4()}),
        source_chunk_ids=frozenset({uuid4()}),
        reviewer="reviewer-01",
        reviewed_at=datetime.now(UTC),
    )


def test_links_two_reviewed_datasets_by_stable_case_id():
    first = retrieval_case("case-001")
    second = retrieval_case("case-002")
    retrieval = (first, second)
    answers = (answer_case("case-002", second.organization_id), answer_case("case-001", first.organization_id))

    bundle = validate_linked_evaluation_datasets(retrieval, answers)

    assert bundle.retrieval_cases == retrieval
    assert bundle.answer_quality_cases == answers


def test_rejects_case_id_join_across_different_businesses():
    retrieval = retrieval_case("case-cross-tenant")
    answers = answer_case("case-cross-tenant", uuid4())

    with pytest.raises(ValueError, match="mismatched business IDs"):
        validate_linked_evaluation_datasets((retrieval,), (answers,))


def test_rejects_retrieval_cases_without_answer_quality_labels():
    with pytest.raises(ValueError, match="missing answer-quality labels"):
        validate_linked_evaluation_datasets(
            (retrieval_case("case-001"), retrieval_case("case-002")),
            (answer_case("case-001"),),
        )


def test_rejects_answer_quality_labels_without_retrieval_cases():
    with pytest.raises(ValueError, match="missing retrieval labels"):
        validate_linked_evaluation_datasets(
            (retrieval_case("case-001"),),
            (answer_case("case-001"), answer_case("case-003")),
        )


def test_rejects_empty_dataset_sides():
    with pytest.raises(ValueError, match="Retrieval relevance dataset must not be empty"):
        validate_linked_evaluation_datasets((), (answer_case("case-001"),))
    with pytest.raises(ValueError, match="Answer-quality dataset must not be empty"):
        validate_linked_evaluation_datasets((retrieval_case("case-001"),), ())


def test_rejects_duplicate_case_ids_within_each_dataset():
    retrieval = retrieval_case("case-duplicate")
    answers = answer_case("case-duplicate")

    with pytest.raises(ValueError, match="Retrieval relevance dataset contains duplicate case IDs"):
        validate_linked_evaluation_datasets((retrieval, retrieval), (answers,))

    with pytest.raises(ValueError, match="Answer-quality dataset contains duplicate case IDs"):
        validate_linked_evaluation_datasets((retrieval,), (answers, answers))
