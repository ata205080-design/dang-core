from datetime import UTC, datetime
from uuid import uuid4

import pytest

from dang.knowledge.answer_quality_dataset import ReviewedAnswerQualityCase
from dang.knowledge.answer_quality_evaluation import (
    AnswerQualityEvaluationReport,
    AnswerQualityEvaluator,
    AnswerQualityJudgement,
    GeneratedAnswerObservation,
)
from dang.knowledge.evaluation_bundle import validate_linked_evaluation_datasets
from dang.knowledge.evaluation_dataset import ReviewedGoldSetCase


class FakeJudge:
    def __init__(self, results):
        self.results = results
        self.calls = []

    async def judge(self, *, query, answer, expected_key_facts, reference_answer):
        self.calls.append((query, answer, expected_key_facts, reference_answer))
        return self.results[query]


def make_retrieval(case_id, organization_id, query, language):
    return ReviewedGoldSetCase(
        case_id=case_id,
        organization_id=organization_id,
        query=query,
        language=language,
        relevant_chunk_ids=frozenset({uuid4()}),
        source_document_ids=frozenset({uuid4()}),
        reviewer="reviewer",
        reviewed_at=datetime.now(UTC),
    )


def make_answer(case_id, organization_id, *, answerability, facts, docs, chunks):
    return ReviewedAnswerQualityCase(
        case_id=case_id,
        organization_id=organization_id,
        answerability=answerability,
        expected_key_facts=tuple(facts),
        reference_answer=None,
        source_document_ids=frozenset(docs),
        source_chunk_ids=frozenset(chunks),
        reviewer="reviewer",
        reviewed_at=datetime.now(UTC),
    )


@pytest.mark.asyncio
async def test_scores_answerability_abstention_key_facts_claims_and_citations():
    org = uuid4()
    doc_a, doc_b, doc_extra = uuid4(), uuid4(), uuid4()
    chunk_a, chunk_b = uuid4(), uuid4()
    retrieval = (
        make_retrieval("case-a", org, "query-a", "fa"),
        make_retrieval("case-b", org, "query-b", "en"),
    )
    answers = (
        make_answer(
            "case-a", org, answerability="answerable", facts=("fact-1", "fact-2"),
            docs={doc_a}, chunks={chunk_a},
        ),
        make_answer(
            "case-b", org, answerability="unanswerable", facts=(),
            docs={doc_b}, chunks={chunk_b},
        ),
    )
    bundle = validate_linked_evaluation_datasets(retrieval, answers)
    observations = (
        GeneratedAnswerObservation(
            case_id="case-a", organization_id=org, answer_text="An answer",
            cited_document_ids=frozenset({doc_a, doc_extra}),
            cited_chunk_ids=frozenset({chunk_a}),
        ),
        GeneratedAnswerObservation(
            case_id="case-b", organization_id=org, answer_text="",
            cited_document_ids=frozenset(), cited_chunk_ids=frozenset(),
        ),
    )
    judge = FakeJudge({
        "query-a": AnswerQualityJudgement(
            predicted_answerability="answerable", abstained=False,
            covered_key_facts=frozenset({"fact-1"}), unsupported_claim_count=1,
        ),
        "query-b": AnswerQualityJudgement(
            predicted_answerability="unanswerable", abstained=True,
            covered_key_facts=frozenset(), unsupported_claim_count=0,
        ),
    })

    report = await AnswerQualityEvaluator().evaluate(bundle, observations, judge=judge)

    assert isinstance(report, AnswerQualityEvaluationReport)
    assert report.overall.case_count == 2
    assert report.overall.answerability_accuracy == 1
    assert report.overall.abstention_precision == 1
    assert report.overall.abstention_recall == 1
    assert report.overall.unanswerable_answer_rate == 0
    assert report.overall.key_fact_case_count == 1
    assert report.overall.key_fact_recall == 0.5
    assert report.overall.unsupported_claims_per_answer == 0.5
    assert report.overall.citation_precision == pytest.approx(1 / 3)
    assert report.overall.citation_recall == 0.5
    assert report.by_language["fa"].key_fact_recall == 0.5
    assert report.by_language["en"].abstention_recall == 1
    assert len(judge.calls) == 2


@pytest.mark.asyncio
async def test_rejects_missing_duplicate_and_cross_business_observations():
    org = uuid4()
    doc, chunk = uuid4(), uuid4()
    retrieval = (make_retrieval("case-a", org, "query-a", "fa"),)
    answers = (
        make_answer(
            "case-a", org, answerability="answerable", facts=("fact",),
            docs={doc}, chunks={chunk},
        ),
    )
    bundle = validate_linked_evaluation_datasets(retrieval, answers)
    judge = FakeJudge({
        "query-a": AnswerQualityJudgement(
            predicted_answerability="answerable", abstained=False,
            covered_key_facts=frozenset({"fact"}), unsupported_claim_count=0,
        )
    })
    evaluator = AnswerQualityEvaluator()

    with pytest.raises(ValueError, match="exact case-ID parity"):
        await evaluator.evaluate(bundle, (), judge=judge)
    observation = GeneratedAnswerObservation(
        case_id="case-a", organization_id=org, answer_text="answer",
        cited_document_ids=frozenset(), cited_chunk_ids=frozenset(),
    )
    with pytest.raises(ValueError, match="duplicate case IDs"):
        await evaluator.evaluate(bundle, (observation, observation), judge=judge)
    wrong_tenant = GeneratedAnswerObservation(
        case_id="case-a", organization_id=uuid4(), answer_text="answer",
        cited_document_ids=frozenset(), cited_chunk_ids=frozenset(),
    )
    with pytest.raises(ValueError, match="mismatched business ID"):
        await evaluator.evaluate(bundle, (wrong_tenant,), judge=judge)


@pytest.mark.asyncio
async def test_rejects_judge_output_that_invents_facts_or_has_invalid_counts():
    org = uuid4()
    retrieval = (make_retrieval("case-a", org, "query-a", "fa"),)
    answers = (
        make_answer(
            "case-a", org, answerability="answerable", facts=("reviewed fact",),
            docs={uuid4()}, chunks={uuid4()},
        ),
    )
    bundle = validate_linked_evaluation_datasets(retrieval, answers)
    observation = GeneratedAnswerObservation(
        case_id="case-a", organization_id=org, answer_text="answer",
        cited_document_ids=frozenset(), cited_chunk_ids=frozenset(),
    )
    invented_fact_judge = FakeJudge({
        "query-a": AnswerQualityJudgement(
            predicted_answerability="answerable", abstained=False,
            covered_key_facts=frozenset({"invented fact"}), unsupported_claim_count=0,
        )
    })
    with pytest.raises(ValueError, match="unknown covered key facts"):
        await AnswerQualityEvaluator().evaluate(bundle, (observation,), judge=invented_fact_judge)

    invalid_count_judge = FakeJudge({
        "query-a": AnswerQualityJudgement(
            predicted_answerability="answerable", abstained=False,
            covered_key_facts=frozenset(), unsupported_claim_count=-1,
        )
    })
    with pytest.raises(ValueError, match="unsupported-claim count"):
        await AnswerQualityEvaluator().evaluate(bundle, (observation,), judge=invalid_count_judge)
