from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True)
class ReviewedAnswerQualityCase:
    """Reviewer-approved answerability and expected-answer labels."""

    case_id: str
    organization_id: UUID
    answerability: str
    expected_key_facts: tuple[str, ...]
    reference_answer: str | None
    source_document_ids: frozenset[UUID]
    source_chunk_ids: frozenset[UUID]
    reviewer: str
    reviewed_at: datetime


_REQUIRED_FIELDS = {
    "case_id",
    "organization_id",
    "answerability",
    "expected_key_facts",
    "reference_answer",
    "source_document_ids",
    "source_chunk_ids",
    "reviewer",
    "reviewed_at",
    "approved",
}


class _DuplicateJSONKeyError(ValueError):
    pass


class _DuplicateUUIDError(ValueError):
    pass


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    record: dict[str, object] = {}
    for key, value in pairs:
        if key in record:
            raise _DuplicateJSONKeyError(f"Duplicate JSON field: {key}")
        record[key] = value
    return record


def _required_text(value: object, field: str, line_number: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Answer-quality line {line_number} field {field} must be non-empty text")
    return value.strip()


def _uuid_set(value: object, field: str) -> frozenset[UUID]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"{field} must be a list of UUID strings")
    parsed = [UUID(item) for item in value]
    if len(parsed) != len(set(parsed)):
        raise _DuplicateUUIDError(f"{field} must not contain duplicate UUIDs")
    return frozenset(parsed)


def load_reviewed_answer_quality_jsonl(content: str) -> tuple[ReviewedAnswerQualityCase, ...]:
    """Load independently reviewed answer-quality labels; never infer ground truth."""
    if not content.strip():
        raise ValueError("Answer-quality set must contain at least one case")

    cases: list[ReviewedAnswerQualityCase] = []
    seen_case_ids: set[str] = set()
    for line_number, raw_line in enumerate(content.splitlines(), start=1):
        if not raw_line.strip():
            continue
        try:
            record = json.loads(raw_line, object_pairs_hook=_unique_object)
        except (json.JSONDecodeError, _DuplicateJSONKeyError) as exc:
            raise ValueError(f"Invalid answer-quality JSON on line {line_number}") from exc
        if not isinstance(record, dict):
            raise TypeError(f"Answer-quality line {line_number} must be a JSON object")

        missing = _REQUIRED_FIELDS - record.keys()
        if missing:
            raise ValueError(
                f"Answer-quality line {line_number} is missing fields: "
                f"{', '.join(sorted(missing))}"
            )
        unexpected = record.keys() - _REQUIRED_FIELDS
        if unexpected:
            raise ValueError(
                f"Answer-quality line {line_number} has unexpected fields: "
                f"{', '.join(sorted(unexpected))}"
            )
        if record["approved"] is not True:
            raise ValueError(f"Answer-quality line {line_number} is not reviewer-approved")

        case_id = _required_text(record["case_id"], "case_id", line_number)
        if case_id in seen_case_ids:
            raise ValueError(f"Duplicate answer-quality case_id: {case_id}")
        seen_case_ids.add(case_id)

        try:
            organization_id = UUID(str(record["organization_id"]))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid organization_id on answer-quality line {line_number}") from exc

        answerability = _required_text(record["answerability"], "answerability", line_number)
        if answerability not in {"answerable", "unanswerable"}:
            raise ValueError(f"Answer-quality line {line_number} has invalid answerability")
        facts_value = record["expected_key_facts"]
        if not isinstance(facts_value, list) or any(
            not isinstance(item, str) or not item.strip() for item in facts_value
        ):
            raise ValueError(f"Answer-quality line {line_number} expected_key_facts must be text list")
        facts = tuple(item.strip() for item in facts_value)
        reference_value = record["reference_answer"]
        if reference_value is not None and (
            not isinstance(reference_value, str) or not reference_value.strip()
        ):
            raise ValueError(f"Answer-quality line {line_number} reference_answer must be null or text")
        reference_answer = reference_value.strip() if isinstance(reference_value, str) else None

        if answerability == "answerable" and not facts and not reference_answer:
            raise ValueError(
                f"Answer-quality line {line_number} answerable cases require key facts or a reference answer"
            )
        if answerability == "unanswerable" and (facts or reference_answer):
            raise ValueError(
                f"Answer-quality line {line_number} unanswerable cases cannot contain an expected answer"
            )

        try:
            document_ids = _uuid_set(record["source_document_ids"], "source_document_ids")
            chunk_ids = _uuid_set(record["source_chunk_ids"], "source_chunk_ids")
            reviewed_at = datetime.fromisoformat(
                _required_text(record["reviewed_at"], "reviewed_at", line_number)
            )
        except _DuplicateUUIDError as exc:
            raise ValueError(f"Invalid answer-quality IDs on line {line_number}: {exc}") from exc
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid typed answer-quality field on line {line_number}") from exc

        if not document_ids:
            raise ValueError(f"Answer-quality line {line_number} has no source document IDs")
        if reviewed_at.tzinfo is None or reviewed_at.utcoffset() is None:
            raise ValueError(f"Answer-quality line {line_number} reviewed_at must include a timezone")
        reviewer = _required_text(record["reviewer"], "reviewer", line_number)

        cases.append(
            ReviewedAnswerQualityCase(
                case_id=case_id,
                organization_id=organization_id,
                answerability=answerability,
                expected_key_facts=facts,
                reference_answer=reference_answer,
                source_document_ids=document_ids,
                source_chunk_ids=chunk_ids,
                reviewer=reviewer,
                reviewed_at=reviewed_at,
            )
        )

    if not cases:
        raise ValueError("Answer-quality set must contain at least one case")
    return tuple(cases)
