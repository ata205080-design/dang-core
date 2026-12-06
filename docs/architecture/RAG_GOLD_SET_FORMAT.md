# RAG reviewed gold-set JSONL format

This format records human-reviewed retrieval relevance labels. It does not create test data, infer relevance, or certify answer quality. Use only approved business documents and reviewer-confirmed chunk IDs.

## One JSON object per line

Required fields:

| Field | Meaning |
|---|---|
| `case_id` | Stable, unique case identifier |
| `organization_id` | UUID of the owning business |
| `query` | User question in its original language |
| `language` | Language/script label used for reporting |
| `relevant_chunk_ids` | Non-empty list of reviewer-confirmed relevant chunk UUIDs |
| `source_document_ids` | Non-empty list of source document UUIDs |
| `reviewer` | Reviewer identifier |
| `reviewed_at` | ISO-8601 timestamp with timezone |
| `approved` | Must be JSON boolean `true` |

Example template (replace every placeholder with real, reviewed values before evaluation):

```json
{
  "case_id": "replace-with-stable-case-id",
  "organization_id": "00000000-0000-4000-8000-000000000001",
  "query": "Replace with a real question in its original language",
  "language": "fa",
  "relevant_chunk_ids": [
    "00000000-0000-4000-8000-000000000002"
  ],
  "source_document_ids": [
    "00000000-0000-4000-8000-000000000003"
  ],
  "reviewer": "reviewer-id",
  "reviewed_at": "2026-12-06T10:00:00+03:30",
  "approved": true
}
```

The UUIDs above are format placeholders only; they are not valid references to DANG records. Do not run the evaluator against this example.

## Validation behavior

The loader rejects malformed JSONL, non-object records, duplicate JSON object keys, unknown or missing fields, unapproved labels, duplicate case IDs, duplicate UUIDs, empty questions/language/reviewer, empty relevance/source lists, invalid UUIDs, and timestamps without a timezone. It preserves Unicode query text and language labels without translation.

The loader adapts reviewed cases to the existing retrieval evaluator. Current metrics include retrieval quality (Recall@k, Precision@k, MRR, nDCG), degraded-source counts, and an explicit cross-tenant leakage count (both aggregate and per language). Foreign-tenant hits are excluded from relevance ranking but are never silently hidden from the report; the release gate requires the leakage count to be zero. These metrics do not measure answer correctness, grounding, abstention, or production readiness.

## Dataset governance

- Keep each dataset scoped to one authorized business or an explicitly approved multi-business evaluation plan.
- Confirm every relevant chunk belongs to the case's business and one of its listed source documents.
- Have a qualified reviewer verify that each label is complete and appropriate for the question.
- Version the dataset and record reviewer, source-document versions, and the code SHA used for each run.
- Do not put secrets, customer personal data, or confidential source text into Git. Store approved datasets in a controlled location and provide them to the evaluation runner at execution time.
- Do not treat synthetic examples or unreviewed labels as golden ground truth.

## Answer-quality labels (separate artifact)

Retrieval relevance labels do not measure whether the generated answer is correct. The separate `answer_quality_dataset.py` loader accepts one reviewer-approved JSON object per line with these fields:

- `case_id`: stable ID matching the retrieval relevance set;
- `organization_id`: UUID of the owning business; it must match the retrieval case business ID;
- `answerability`: `answerable` or `unanswerable`;
- `expected_key_facts`: reviewer-authored facts for answerable cases (may be empty for unanswerable cases);
- `reference_answer`: optional reviewer-authored reference answer; required facts or a reference answer must exist for answerable cases;
- `source_document_ids` and `source_chunk_ids`: source UUID references (at least one source document is required);
- `reviewer`, timezone-aware `reviewed_at`, and `approved: true`.

Unanswerable cases must not contain expected facts or a reference answer. The linked-bundle validator additionally rejects any case whose business ID differs between the two artifacts. The loader validates structure and approval only; it does not calculate answer correctness or substitute generated text for reviewer labels. The actual reviewed dataset and answer-scoring protocol remain external acceptance evidence.
