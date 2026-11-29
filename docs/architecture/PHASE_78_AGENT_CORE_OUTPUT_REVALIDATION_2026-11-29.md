# Phase 78 — Agent Core Output Revalidation

Date: 2026-11-29

## Finding

The dispatcher validates successful executor output against the registered output schema. Agent Core previously trusted a `SUCCEEDED` result from its dispatcher boundary without independently checking that the payload was present or matched the planned tool's output schema.

That meant an alternate, faulty, or substituted dispatcher could allow an invalid result to be marked as a successful dependency and passed to later steps or the final response generator.

## Changes

- Agent Core independently checks every `SUCCEEDED` result before accepting it as a successful step.
- A missing result payload is converted to an `ACCEPTED` quarantine result with `EXECUTOR_OUTPUT_MISSING`.
- A result that violates a non-empty registered output schema is converted to an `ACCEPTED` quarantine result with `EXECUTOR_OUTPUT_SCHEMA_MISMATCH`.
- Quarantined output is cleared from the result object, is not added to the successful dependency map, is not sent to the final responder, and stops subsequent steps.
- The Agent Core returns `in_progress`, preventing the invalid result from being represented as a terminal failure or a completed action.
- Regression tests cover missing and schema-invalid output and assert no dependent step or final responder runs.

## Verification

- Workflow runs `46271642336`, `46271642303`, and `46271642322` completed before any job step started; job records show `runner_id=0`, empty runner names and empty step arrays. No test or lint command ran.

- `agent.py`, `tests/test_agent_core.py`, and this document were written only on `integration/dang-backend-safe-consolidation-2026-11-29` and fetched back for exact-content verification.
- No local pytest/Ruff execution is claimed.
- Recent GitHub Actions jobs have failed before runner allocation (`runner_id=0`, no steps); runtime verification remains pending.

## Safety boundary

No Supabase schema/data/migration, n8n workflow, Cloudflare configuration, Neon resource, payment configuration, secret, production deployment, PR merge, or default branch was changed.

## Gate

Source-level output revalidation and regression coverage are recorded. Runtime verification remains pending; this phase is not frozen.
