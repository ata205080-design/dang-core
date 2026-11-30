# Phases 176–180 — Durable operation lifecycle audit

## Scope and method

This is a source-level audit of the existing backend implementation on `feature/backend-architecture-alignment`. It covers crash recovery, concurrent workers, retry/dead-letter behavior, tenant and result security, and approval lifecycle continuity. No production database, deployment, provider, or workflow rerun was used. No test result is inferred from source inspection.

## Phase 176 — Crash recovery and completion windows

### Source evidence reviewed

- `OperationOutboxWorker._process_event` persists the operation completion before acknowledging the corresponding outbox event.
- A crash after operation completion but before outbox acknowledgement leaves a reclaimable outbox event. On redelivery, the worker observes the operation's terminal state and acknowledges without repeating the external handler.
- A running operation whose lease expires is converted to `unknown_outcome` by `claim_agent_operation` / `reconcile_expired_agent_operations`; it is not automatically executed again because an external side effect may already have occurred.
- If completion persistence fails after the handler returns, the worker does not blindly redeliver the operation. The operation lease/reconciliation path remains authoritative.

### Result

No additional deterministic crash-window defect was established from the reviewed source. The safety model intentionally favors quarantine over at-least-once side-effect replay. Crash injection tests still need to run against PostgreSQL 17 and a controllable handler.

## Phase 177 — Concurrent worker claims and fencing

### Source evidence reviewed

- Outbox claim uses `FOR UPDATE SKIP LOCKED`, updates the selected row to `processing`, increments attempts, and assigns a fresh UUID lease token and worker identity.
- Operation claim locks the row with `FOR UPDATE` and scopes it by both organization ID and operation ID.
- Operation renewal and completion require organization, operation ID, worker identity (for renewal), lease token, and lease generation; both also require a live lease.
- Outbox renewal, completion, and failure require the current outbox lease token and a non-expired lease.
- The worker validates the claimed operation's organization, operation ID, actor, worker identity, status, lease token, generation, and timezone-aware expiry before invoking the handler.

### Result

The reviewed SQL and worker paths provide row-level claim serialization and stale-owner fencing. No additional deterministic concurrency defect was established by source inspection. Simultaneous multi-session PostgreSQL tests remain unexecuted.

## Phase 178 — Retry, attempt limits, and dead-letter behavior

### Source evidence reviewed

- Outbox claims exclude rows at or above their configured maximum attempt count.
- Expired processing rows at the maximum attempt count are moved to `dead_letter` during claim processing.
- `fail_agent_outbox` checks the current live lease token, bounds retry delay and max attempts, clears lease ownership, and either schedules `pending` or moves to `dead_letter`.
- Operation completion records `next_attempt_at` for `retryable_failure`; a redelivered event encountering an operation that is not yet due is rescheduled rather than executed.
- The worker uses one-event-at-a-time claiming so a later event does not wait behind earlier handlers while its lease expires.

### Result

No additional deterministic retry/dead-letter defect was established from the reviewed code. Boundary behavior (last attempt, simultaneous expiry/reclaim, and retry timestamp ordering) requires executable SQL contract tests.

## Phase 179 — Tenant boundaries and sensitive-result protection

### Source evidence reviewed

- Operation claim and status operations are organization-scoped; the user-facing status RPC uses the caller's user access token.
- The worker takes the operation ID from the relational outbox foreign key, not from the untrusted JSON payload, and rejects a conflicting payload operation ID.
- The worker verifies that the claimed operation's organization and ID match the outbox event before execution.
- Durable result filtering rejects nested sensitive result keys in Python and the SQL migration also defines a recursive JSONB sensitive-key check before persistence/resolution.
- Unknown-outcome resolution is restricted in SQL to an active organization owner/admin/manager, terminal resolutions, a bounded reason, and safe result data.

### Result

No additional deterministic tenant-boundary or sensitive-result defect was established in the inspected paths. Full RLS and grants verification remains dependent on the authoritative baseline migrations and PostgreSQL execution.

## Phase 180 — Approval lifecycle and Durable Resume readiness

### Source evidence reviewed

- The foreground dispatcher creates an approval request with an execution snapshot containing tool ID, tool version, arguments, and idempotency key.
- Approval validation binds organization, request ID, requester, a different approver, payload fingerprint, tool ID/version, and expiry.
- After approval, the dispatcher retrieves and compares the stored execution snapshot before accepting the durable operation.
- The generic durable operation resume path is not a substitute for approval-specific resumption. The operation worker does not itself persist or resume a suspended AgentCore plan at an approval gate.

### Confirmed blocker

Approval-specific Durable Resume remains incomplete. The approved plan envelope, exact pending step, approval ID, approved execution snapshot, durable checkpoint linkage, fresh run fencing, original tool idempotency key, and audit linkage must be persisted and atomically validated before resuming the exact suspended execution. A fresh request must not be allowed to mutate the approved execution snapshot. Do not route `waiting_for_approval` through generic Durable Run resume.

### Result

Phase 180 is a blocker confirmation, not a completion claim. AgentCore must remain disconnected from Durable Run until this lifecycle is implemented and tested end-to-end.

## Consolidated outcome

- Phases 176–179: no new deterministic defect established by source review; these are not test passes.
- Phase 180: approval-specific durable resume remains an explicit implementation and validation blocker.
- The seven authoritative historical baseline SQL sources remain missing and must be recovered from the original workspace or a verified backup. They must not be reconstructed from schema snapshots.
- PostgreSQL 17 migration replay, SQL concurrency/fencing tests, Python/Ruff tests, and Squid runtime validation remain unverified.
- CI runs triggered by earlier commits failed before executable steps (`steps: null`). No manual rerun was initiated; the precise cause is not established by available job metadata.

## Safety boundary

No source code implementation change was justified by these five source audits. No production migration, schema/data mutation, deployment, live provider activation, AgentCore wiring, merge, or change to PR #4 / PR #6 was performed. PR #7 remains Draft and unmerged.
