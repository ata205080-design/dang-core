# Phase 146 — Native FastAPI Operation Outbox Scheduler

Date: 2026-11-30
Branch: `feature/operation-ledger-outbox`
Status: source implementation added; CI/runtime validation pending; scheduler disabled by default.

## Objective

Move operation-outbox polling into the Python/FastAPI process using APScheduler. Do not require external integration provider or an external workflow engine to trigger accepted DANG operations.

## Implemented

- Added `APScheduler>=3.10,<4` as a backend runtime dependency.
- Added `dang.tools.operation_scheduler.build_operation_scheduler`.
- The scheduler invokes only the existing `OperationOutboxWorker.run_once`; it does not own business-operation state or queue contents.
- Supabase/PostgreSQL remains the durable source of truth for accepted operations, outbox events, retries, lease tokens, lease generations, and terminal outcomes.
- The scheduler is constructed only when `DANG_OPERATION_SCHEDULER_ENABLED=true`.
- Scheduler startup and shutdown are tied to the FastAPI lifespan.
- The polling job has a bounded interval and batch size, `max_instances=1`, coalescing, and bounded misfire handling.
- Scheduled exceptions are logged and the next polling interval remains available.
- The existing authenticated manual `POST /internal/operations/run-batch` endpoint is retained for controlled maintenance.
- Added tests for disabled-by-default behavior, missing worker rejection, FastAPI lifespan start/stop, and invalid interval rejection.

## Configuration

- `DANG_OPERATION_WORKER_ENABLED=false`: constructs the operation worker only when explicitly enabled.
- `DANG_OPERATION_WORKER_WEBHOOK_KEY`: existing strong internal key required by worker construction/manual endpoint.
- `DANG_OPERATION_SCHEDULER_ENABLED=false`: scheduler remains off unless explicitly enabled.
- `DANG_OPERATION_SCHEDULER_INTERVAL_SECONDS=5`: valid range 1–300.
- `DANG_OPERATION_SCHEDULER_BATCH_SIZE=25`: valid range 1–100.

Both worker and scheduler remain disabled by default. No environment secret was created or changed.

## Concurrency and durability

APScheduler is only the in-process polling clock. It is not a durable queue and does not provide exactly-once execution. Database row locks, outbox leases, operation lease generations, and the worker's unknown-outcome quarantine remain authoritative.

Multiple application replicas may poll concurrently without claiming the same leased event; however, configure worker capacity deliberately and monitor queue age, retries, dead letters, lease loss, and `unknown_outcome` operations. The in-memory APScheduler job is recreated at process startup; the business operations remain durable in Supabase.

## Safety and non-actions

- No migration was applied to canonical Supabase.
- No Supabase schema, RLS policy, RPC, row, storage object, or secret was changed.
- No scheduler or worker was enabled in a live environment.
- No external integration provider workflow, credential, or activation state was changed.
- No merge, deployment, or default-branch update was performed.
- The separate AgentCore durable-run integration remains blocked by Phase 145; this scheduler does not bypass that gate.
- The canonical seven-migration source recovery blocker remains unchanged.

## Validation

Source-level tests were added. A fresh GitHub Actions run for head `b7ca302f1ed3a1086c93d0fc692b0e60eea1dee4` (run `46415013940`, job `141835368371`) completed as failed before any job steps were reported (`steps: null`, no job log URL); the failure is consistent with the previously documented runner-allocation issue and provides no actionable code-level test result. No test-pass claim or production runtime verification is made.

## Post-review correction

A source review found that create_app initially passed operation_worker into the scheduler builder before assigning it from the configured AgentCore runtime. This could raise UnboundLocalError during application construction. The wiring was reordered so the worker, ledger, and worker key are resolved before scheduler construction. The existing default-configuration application test exercises the no-worker path; scheduler-enabled tests cover missing-worker rejection and FastAPI lifespan lifecycle.

Correction commit: 0c8f7081b573abbcaec2c039c4a36c2b39ef58a.

This correction is source-only until the fresh Python Quality workflow completes. No successful test run is claimed yet.

## Next gate

1. Confirm GitHub Actions runs Ruff and the complete pytest suite on the new head.
2. Replay the outbox migrations and SQL contract tests against a disposable PostgreSQL environment.
3. Recover and verify the exact seven canonical baseline migrations.
4. Only after staging review and explicit approval may the operation worker/scheduler be enabled in a deployment.
