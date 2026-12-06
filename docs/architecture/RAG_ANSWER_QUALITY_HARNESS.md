# DANG RAG Answer-Quality Harness

## Purpose

This harness evaluates generated RAG answers against independently reviewed labels. It is separate from the DANG answer-generation pipeline: it does not select a Gemini model, change prompts, or call a model by itself.

## Inputs

The harness requires three artifacts:

1. A reviewed retrieval relevance JSONL dataset.
2. A separately reviewed answer-quality JSONL dataset.
3. Generated answer observations collected from a test run.

The two reviewed datasets are linked by stable `case_id` and must agree on `organization_id`. Missing, duplicate, or cross-business IDs are rejected. The loader never invents labels or reference answers.

Each generated observation contains the case ID, business ID, answer text, and cited source document/chunk IDs. Observations must have exact case-ID parity with the reviewed answer-quality dataset.

## Metrics

`AnswerQualityEvaluator` accepts an injected `AnswerQualityJudge` implementation and returns overall and per-language metrics:

- Answerability accuracy: correct answerable/unanswerable classification.
- Abstention precision and recall: correctness of abstaining on unanswerable cases.
- Unanswerable answer rate: fraction of unanswerable cases where the system did not abstain.
- Key-fact recall: fraction of reviewer-approved key facts the judge finds covered.
- Unsupported claims per answer: judge-reported unsupported claim count.
- Citation precision and recall: deterministic comparison of cited document/chunk IDs with reviewed source IDs.

The judge must return structured answerability, abstention, covered-key-fact, and unsupported-claim fields. The evaluator rejects unknown key facts, invalid counts, mismatched business IDs, and missing/duplicate observations.

## Judge boundary

The judge is a dependency supplied by the caller. A future Gemini or other model adapter must be implemented independently, versioned, and evaluated for judge reliability. The generated answer must be treated as untrusted input to the judge. Do not let the judge modify source labels or the original evaluation datasets.

CI uses a deterministic fake judge to test metric calculations and validation. This verifies the harness mechanics, not the semantic reliability of a real model judge.

## CI gates

The RAG Quality workflow runs:

- Retrieval metric tests and reviewed JSONL loader tests.
- Answer-quality metric tests, including multilingual breakdown and tenant/case parity checks.
- RAG-scoped Ruff lint.
- Disposable PostgreSQL migration, RLS, Storage, ingestion, RPC, and privilege regression tests.
- ClamAV scanner and OCR runtime preflight tests.

The workflow uses an isolated disposable PostgreSQL service. It does not connect to or mutate the live DANG Supabase project.

## Remaining production acceptance evidence

A passing CI run does not mean production answer quality is proven. Production acceptance still requires:

- A reviewer-approved, representative golden set (target at least 50 cases, with unanswerable cases and multilingual coverage).
- A real generated-observation export from the DANG RAG runtime.
- A versioned judge adapter and a judge reliability review.
- Agreed pass/fail thresholds for each metric.
- Live database migration and runtime verification after the canonical baseline-source recovery blocker is resolved.

Until those items exist, report the harness implementation and CI status separately from production RAG acceptance.
