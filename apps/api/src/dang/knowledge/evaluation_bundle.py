from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from dang.knowledge.answer_quality_dataset import ReviewedAnswerQualityCase
from dang.knowledge.evaluation_dataset import ReviewedGoldSetCase


@dataclass(frozen=True)
class ReviewedEvaluationBundle:
    """Two independently reviewed datasets joined by their stable case IDs."""

    retrieval_cases: tuple[ReviewedGoldSetCase, ...]
    answer_quality_cases: tuple[ReviewedAnswerQualityCase, ...]


def validate_linked_evaluation_datasets(
    retrieval_cases: Sequence[ReviewedGoldSetCase],
    answer_quality_cases: Sequence[ReviewedAnswerQualityCase],
) -> ReviewedEvaluationBundle:
    """Require exact case-ID parity without synthesizing or modifying labels."""
    if not retrieval_cases:
        raise ValueError("Retrieval relevance dataset must not be empty")
    if not answer_quality_cases:
        raise ValueError("Answer-quality dataset must not be empty")

    retrieval_ids = {case.case_id for case in retrieval_cases}
    answer_quality_ids = {case.case_id for case in answer_quality_cases}
    if retrieval_ids != answer_quality_ids:
        missing_answers = sorted(retrieval_ids - answer_quality_ids)
        missing_retrieval = sorted(answer_quality_ids - retrieval_ids)
        raise ValueError(
            "Evaluation datasets have mismatched case IDs "
            f"(missing answer-quality labels: {missing_answers}; "
            f"missing retrieval labels: {missing_retrieval})"
        )

    return ReviewedEvaluationBundle(
        retrieval_cases=tuple(retrieval_cases),
        answer_quality_cases=tuple(answer_quality_cases),
    )
