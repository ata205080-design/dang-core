from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from dang.knowledge.evaluation_bundle import ReviewedEvaluationBundle


@dataclass(frozen=True)
class GeneratedAnswerObservation:
    """One generated answer and its citations for a reviewed evaluation case."""

    case_id: str
    organization_id: UUID
    answer_text: str
    cited_document_ids: frozenset[UUID]
    cited_chunk_ids: frozenset[UUID]


@dataclass(frozen=True)
class AnswerQualityJudgement:
    """Structured output from a separately configured answer-quality judge."""

    predicted_answerability: str
    abstained: bool
    covered_key_facts: frozenset[str]
    unsupported_claim_count: int


class AnswerQualityJudge(Protocol):
    async def judge(
        self,
        *,
        query: str,
        answer: str,
        expected_key_facts: tuple[str, ...],
        reference_answer: str | None,
    ) -> AnswerQualityJudgement: ...


@dataclass(frozen=True)
class AnswerQualityMetrics:
    case_count: int
    answerability_accuracy: float
    abstention_precision: float
    abstention_recall: float
    unanswerable_answer_rate: float
    key_fact_case_count: int
    key_fact_recall: float
    unsupported_claims_per_answer: float
    citation_precision: float
    citation_recall: float


@dataclass(frozen=True)
class AnswerQualityEvaluationReport:
    overall: AnswerQualityMetrics
    by_language: dict[str, AnswerQualityMetrics]


class AnswerQualityEvaluator:
    """Evaluate generated answers against reviewed labels using a pluggable judge.

    The judge is deliberately injected: this module does not select a model,
    make network calls, or change the DANG answer-generation pipeline.
    Citation precision/recall is calculated deterministically from reviewed
    source IDs and the citations attached to each generated answer.
    """

    async def evaluate(
        self,
        bundle: ReviewedEvaluationBundle,
        observations: Sequence[GeneratedAnswerObservation],
        *,
        judge: AnswerQualityJudge,
    ) -> AnswerQualityEvaluationReport:
        if not observations:
            raise ValueError("Answer-quality evaluation requires generated observations")

        answer_cases = {case.case_id: case for case in bundle.answer_quality_cases}
        retrieval_cases = {case.case_id: case for case in bundle.retrieval_cases}
        observation_ids = [item.case_id for item in observations]
        if len(observation_ids) != len(set(observation_ids)):
            raise ValueError("Generated observations contain duplicate case IDs")
        if set(observation_ids) != set(answer_cases):
            raise ValueError("Generated observations must have exact case-ID parity with reviewed labels")

        observation_by_id = {item.case_id: item for item in observations}
        language_scores: dict[str, list[tuple[float, ...]]] = defaultdict(list)

        for case_id in sorted(answer_cases):
            reviewed = answer_cases[case_id]
            retrieval = retrieval_cases[case_id]
            observed = observation_by_id[case_id]
            if observed.organization_id != reviewed.organization_id:
                raise ValueError(f"Generated observation has mismatched business ID: {case_id}")
            if retrieval.organization_id != reviewed.organization_id:
                raise ValueError(f"Reviewed evaluation bundle has mismatched business ID: {case_id}")
            if not isinstance(observed.answer_text, str):
                raise ValueError(f"Generated answer must be text: {case_id}")

            judgement = await judge.judge(
                query=retrieval.query,
                answer=observed.answer_text,
                expected_key_facts=reviewed.expected_key_facts,
                reference_answer=reviewed.reference_answer,
            )
            if judgement.predicted_answerability not in {"answerable", "unanswerable"}:
                raise ValueError(f"Judge returned invalid answerability for case: {case_id}")
            if not isinstance(judgement.abstained, bool):
                raise ValueError(f"Judge returned invalid abstention flag for case: {case_id}")
            if (
                isinstance(judgement.unsupported_claim_count, bool)
                or not isinstance(judgement.unsupported_claim_count, int)
                or judgement.unsupported_claim_count < 0
            ):
                raise ValueError(f"Judge returned invalid unsupported-claim count for case: {case_id}")
            if not judgement.covered_key_facts.issubset(set(reviewed.expected_key_facts)):
                raise ValueError(f"Judge returned unknown covered key facts for case: {case_id}")
            if reviewed.answerability == "unanswerable" and judgement.covered_key_facts:
                raise ValueError(f"Unanswerable case cannot have covered key facts: {case_id}")

            expected_sources = (
                {("document", item) for item in reviewed.source_document_ids}
                | {("chunk", item) for item in reviewed.source_chunk_ids}
            )
            cited_sources = (
                {("document", item) for item in observed.cited_document_ids}
                | {("chunk", item) for item in observed.cited_chunk_ids}
            )
            supported_citations = len(expected_sources & cited_sources)
            citation_precision = supported_citations / len(cited_sources) if cited_sources else 0.0
            citation_recall = supported_citations / len(expected_sources) if expected_sources else 0.0
            key_fact_recall = (
                len(judgement.covered_key_facts) / len(reviewed.expected_key_facts)
                if reviewed.expected_key_facts
                else 0.0
            )
            language_scores[retrieval.language.strip().lower()].append(
                (
                    float(judgement.predicted_answerability == reviewed.answerability),
                    float(judgement.abstained),
                    float(reviewed.answerability == "unanswerable"),
                    float(judgement.unsupported_claim_count),
                    key_fact_recall,
                    float(bool(reviewed.expected_key_facts)),
                    citation_precision,
                    citation_recall,
                )
            )

        flattened = [score for scores in language_scores.values() for score in scores]
        return AnswerQualityEvaluationReport(
            overall=_aggregate_answer_quality(flattened),
            by_language={
                language: _aggregate_answer_quality(scores)
                for language, scores in sorted(language_scores.items())
            },
        )


def _aggregate_answer_quality(scores: Sequence[tuple[float, ...]]) -> AnswerQualityMetrics:
    if not scores:
        raise ValueError("Cannot aggregate an empty answer-quality evaluation set")
    count = len(scores)
    true_abstentions = sum(
        1 for score in scores if score[1] == 1.0 and score[2] == 1.0
    )
    predicted_abstentions = sum(score[1] for score in scores)
    unanswerable_count = sum(score[2] for score in scores)
    key_fact_cases = sum(score[5] for score in scores)
    return AnswerQualityMetrics(
        case_count=count,
        answerability_accuracy=sum(score[0] for score in scores) / count,
        abstention_precision=(
            true_abstentions / predicted_abstentions if predicted_abstentions else 0.0
        ),
        abstention_recall=(
            true_abstentions / unanswerable_count if unanswerable_count else 0.0
        ),
        unanswerable_answer_rate=(
            sum(1 for score in scores if score[2] == 1.0 and score[1] == 0.0)
            / unanswerable_count
            if unanswerable_count
            else 0.0
        ),
        key_fact_case_count=int(key_fact_cases),
        key_fact_recall=(
            sum(score[4] for score in scores) / key_fact_cases if key_fact_cases else 0.0
        ),
        unsupported_claims_per_answer=sum(score[3] for score in scores) / count,
        citation_precision=sum(score[6] for score in scores) / count,
        citation_recall=sum(score[7] for score in scores) / count,
    )
