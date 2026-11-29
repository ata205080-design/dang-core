# Phase 73 — Idempotency Replay Request-ID Binding

Date: 2026-11-29

## Finding

The shared helper `_restore_validated_replay(..., request_id=...)` validated a persisted/in-memory `ToolExecutionResult` and returned it unchanged. The caller supplied the currently authenticated request ID, but the helper retained the request ID stored in the earlier result.

This affected both:
- in-memory idempotency replay;
- durable Supabase idempotency replay (`ReservationOutcome.REPLAYED`).

The durable `IN_PROGRESS` branch already rebound the accepted result to the current request ID, which made the replayed terminal-result behavior inconsistent.

## Change

- `apps/api/src/dang/tools/dispatcher.py`: after validating the stored result and its output schema, return a model copy with `request_id` set to the current trusted request context's ID.
- `tests/test_tool_dispatcher.py`: add a regression test that executes once, retries with the same idempotency key and payload but a new request ID, and verifies that the replay returns the current request ID without a second executor call.
- `tests/test_tool_dispatcher_durable.py`: strengthen the durable replay test to assert the current request ID is returned.

The payload fingerprint, idempotency key, actor binding, persisted result, executor behavior, and replay decision are unchanged. No additional external execution is performed.

## Verification

- All three modified files were fetched before update, written only on `integration/dang-backend-safe-consolidation-2026-11-29`, and fetched back after update; exact content matched.
- No local pytest/Ruff execution is claimed.
- GitHub Actions remains unable to allocate a runner in the latest observed runs (`runner_id=0`, empty runner name, no steps). Therefore the new regression tests are authored but not executed.

## Safety boundary

No Supabase schema/data or migration was changed. No n8n workflow was activated or modified. No Cloudflare, Neon, payment, secret, production deployment, PR merge, or default-branch change was made.

## Gate

Source correction and regression-test source are recorded. Runtime verification remains pending; this phase is not frozen.

## CI result for this phase

The two push-triggered workflow runs for this phase's commit completed as failures. Their job records report `runner_id=0`, empty runner names, and empty step arrays. The regression tests therefore remain unexecuted; this is not evidence that the code or tests themselves failed.
