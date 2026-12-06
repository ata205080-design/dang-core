from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from dang.knowledge.evaluation import RetrievalEvaluationCase


@dataclass(frozen=True)
class ReviewedGoldSetCase:
    """A reviewer-approved, source-grounded retrieval evaluation case."""

    case_id: str
    organization_id: UUID
    query: str
    language: str
    relevant_chunk_ids: frozenset[UUID]
    source_document_ids: frozenset[UUID]
    reviewer: str
    reviewed_at: datetime

    def to_retrieval_case(self) -> RetrievalEvaluationCase:
        return RetrievalEvaluationCase(
            organization_id=self.organization_id,
            query=self.query,
            language=self.language,
            relevant_chunk_ids=self.relevant_chunk_ids,
        )


def load_reviewed_gold_set_jsonl(content: str) -> tuple[ReviewedGoldSetCase, ...]:
    """Parse a JSONL gold set and reject unreviewed or ambiguous ground truth.

    Each non-empty line must be a JSON object with:
    case_id, organization_id, query, language, relevant_chunk_ids,
    source_document_ids, reviewer, reviewed_at, and approved=true.
    """
    if not content.strip():
        raise ValueError("Gold set must contain at least one case")

    cases: list[ReviewedGoldSetCase] = []
    seen_case_ids: set[str] = set()
    for line_number, raw_line in enumerate(content.splitlines(), start=1):
        if not raw_line.strip():
            continue
        try:
            record = json.loads(raw_line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON on line {line_number}") from exc
        if not isinstance(record, dict):
            raise ValueError(f"Gold set line {line_number} must be a JSON object")

        required = {
            "case_id",
            "organization_id",
            "query",
            "language",
            "relevant_chunk_ids",
            "source_document_ids",
            "reviewer",
            "reviewed_at",
            "approved",
        }
        missing = required - record.keys()
        if missing:
            raise ValueError(
                f"Gold set line {line_number} is missing fields: "
                f"{', '.join(sorted(missing))}"
            )
        if record["approved"] is not True:
            raise ValueError(f"Gold set line {line_number} is not reviewer-approved")

        case_id = _required_text(record["case_id"], "case_id", line_number)
        if case_id in seen_case_ids:
            raise ValueError(f"Duplicate gold set case_id: {case_id}")
        seen_case_ids.add(case_id)

        query = _required_text(record["query"], "query", line_number)
        language = _required_text(record["language"], "language", line_number)
        reviewer = _required_text(record["reviewer"], "reviewer", line_number)
        try:
            organization_id = UUID(str(record["organization_id"]))
            chunk_ids = _uuid_set(record["relevant_chunk_ids"], "relevant_chunk_ids")
            document_ids = _uuid_set(record["source_document_ids"], "source_document_ids")
            reviewed_at = datetime.fromisoformat(
                _required_text(record["reviewed_at"], "reviewed_at", line_number)
                .replace("Z", "+00:00")
            )
        except _DuplicateUUIDError:
            raise
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid typed field on gold set line {line_number}") from exc

        if not chunk_ids:
            raise ValueError(f"Gold set line {line_number} has no relevant chunk IDs")
        if not document_ids:
            raise ValueError(f"Gold set line {line_number} has no source document IDs")
        if reviewed_at.tzinfo is None or reviewed_at.utcoffset() is None:
            raise ValueError(f"Gold set line {line_number} reviewed_at must include a timezone")

        cases.append(
            ReviewedGoldSetCase(
                case_id=case_id,
                organization_id=organization_id,
                query=query,
                language=language,
                relevant_chunk_ids=chunk_ids,
                source_document_ids=document_ids,
                reviewer=reviewer,
                reviewed_at=reviewed_at,
            )
        )

    if not cases:
        raise ValueError("Gold set must contain at least one case")
    return tuple(cases)


def _required_text(value: object, field: str, line_number: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Gold set line {line_number} field {field} must be non-empty text")
    return value.strip()


class _DuplicateUUIDError(ValueError):
    pass


def _uuid_set(value: object, field: str) -> frozenset[UUID]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"{field} must be a list of UUID strings")
    parsed = [UUID(item) for item in value]
    if len(parsed) != len(set(parsed)):
        raise _DuplicateUUIDError(f"{field} must not contain duplicate UUIDs")
    return frozenset(parsed)
