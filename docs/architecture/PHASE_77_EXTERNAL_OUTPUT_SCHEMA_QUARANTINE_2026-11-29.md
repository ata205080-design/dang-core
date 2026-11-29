# Phase 77 — External Output Schema Quarantine

Date: 2026-11-29

## Finding

The dispatcher validated a successful external executor response against the registered tool output schema. However, a missing success payload or a JSON Schema mismatch raised a generic validation/value error. The generic handler converted that into terminal `FAILED`, and the durable path then called `complete_idempotency`.

The external side effect may already have completed even when its returned payload is malformed. A terminal failure classification can incorrectly imply that a fresh execution is safe.

## Changes

- `ExternalExecutionUncertain` now accepts an explicit error code while preserving the existing default code for existing callers.
- A successful external execution with no result payload is quarantined as `ACCEPTED` with `EXECUTOR_OUTPUT_MISSING`.
- A successful external execution whose result violates the registered output schema is quarantined as `ACCEPTED` with `EXECUTOR_OUTPUT_SCHEMA_MISMATCH`.
- The existing accepted persistence path records the outcome as accepted/uncertain; it does not call terminal `complete_idempotency`.
- The quarantine response preserves the specific reason in its message and error code so reconciliation can distinguish a missing payload from an output-schema mismatch.
- Durable regression tests cover both missing and schema-invalid success payloads, and assert accepted persistence, no terminal completion, and one executor call.

## Verification

- Workflow runs `46271327873`, `46271327820`, and `46271327859` failed before any job step started; job records show `runner_id=0`, empty runner names and empty step arrays. No test or lint command ran. Follow-up runs `46271392904`, `46271392913`, and `46271392898` for the dispatcher message refinement also failed before any job step started; runtime verification remains unavailable.

- All modified source/test files were fetched before update, written only on `integration/dang-backend-safe-consolidation-2026-11-29`, and fetched back with exact content matches.
- No local pytest/Ruff execution is claimed.
- GitHub Actions runner allocation is still unreliable; runtime verification remains pending.

## Safety boundary

No Supabase schema/data/migration, n8n workflow, Cloudflare configuration, Neon resource, payment configuration, secret, production deployment, PR merge, or default branch was changed.

## Gate

Source-level quarantine and regression coverage are recorded. Runtime verification remains pending; this phase is not frozen.
