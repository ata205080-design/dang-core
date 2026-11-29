# DANG Idempotency Implementation Gap Audit

Status: SOURCE REVIEW ONLY. No application code, database schema, Supabase project, Cloudflare Worker, or n8n workflow was changed by this audit.

Reviewed branch: `feat/idempotency-state-machine-design`
Reviewed commit: `e0d939492944a18d746af8888c162705279d8d30`

## 1. Executive finding

DANG already has durable tool-execution idempotency and lease fencing. A second independent idempotency subsystem must not be added until the existing implementation is reconciled with the broader operation-level design.

The current implementation is a useful tool-execution guard, but it does not yet implement the complete operation state machine and transactional outbox described in `IDEMPOTENCY_STATE_MACHINE_DESIGN.md`.

## 2. Existing implementation confirmed in source

- `ToolDispatcher` validates the tool, authorization policy, tool version, and input schema before computing a canonical SHA-256 fingerprint.
- With durable persistence configured, it calls `reserve_execution_idempotency`, distinguishes acquired/in-progress/replayed/conflict outcomes, and completes terminal success/failure through a lease-token-guarded RPC.
- `SupabaseExecutionPersistence` wraps the reserve and complete RPCs and validates their response shapes.
- The migration `20261126180000_dang_tool_execution_persistence.sql` creates `execution_idempotency` with a unique key on `(organization_id, idempotency_key)`.
- The later migration `20261126220000_dang_idempotency_lease_fencing.sql` adds a UUID lease token, reclaims expired reservations with a new token, and requires that token when persisting a terminal result.
- Separate agent-run lease and run-step persistence already exist. These controls must not be mistaken for an operation-level transactional outbox.

## 3. Material gaps against the approved design

### G1 — Idempotency identity scope differs

The design specifies:
`(organization_id, actor_user_id, operation_type, idempotency_key)`.

The current database uniqueness scope is only:
`(organization_id, idempotency_key)`.

The current tool fingerprint includes organization, tool ID/version, and arguments, but not the authenticated actor. Consequently, the existing behavior does not implement actor-scoped idempotency. This must be resolved deliberately; do not silently change the unique key or historical migration.

### G2 — Current state machine is narrower

The existing execution-idempotency table uses `reserved`, `succeeded`, and `failed`. The broader design requires durable operation states including `accepted`, `running`, `retryable_failure`, `final_failure`, and `cancelled` (plus explicit handling of uncertain external outcomes where applicable).

The current reservation is not equivalent to a committed `ACCEPTED` operation with a durable outbox event.

### G3 — No atomic operation/outbox acceptance path is established

The inspected dispatcher reserves idempotency and then invokes its executor. The reviewed persistence adapter exposes reserve/complete RPCs, but no matching atomic operation-plus-outbox acceptance contract was found in those files.

Do not claim at-least-once outbox delivery or atomic enqueue until a durable outbox schema, transaction boundary, publisher, and idempotent consumer are implemented and tested.

### G4 — External side-effect ambiguity remains

A worker may perform an external side effect and fail before recording its terminal result. A reclaimed lease and fencing token prevent a stale worker from overwriting the database result, but do not by themselves prevent the external side effect from being repeated.

The adapter contract must distinguish downstream idempotency support, safe retry, reconciliation, and `UNKNOWN_OUTCOME`.

### G5 — Retry semantics need explicit policy

The current terminal persistence accepts only `succeeded` and `failed`; the inspected interface does not model retryable versus final failure, backoff scheduling, or attempt limits as an operation-level lifecycle.

## 4. Recommended implementation sequence

1. Preserve the existing tool-level idempotency API and migrations; do not retrofit historical migrations.
2. Decide whether tool executions are the first operation type or whether the operation ledger is a separate generic layer. Prefer one shared operation identity and avoid two competing sources of truth.
3. Add a new forward-only migration proposal (not applied) for actor/operation scope, operation records, and outbox with tenant-safe constraints and narrowly scoped RPC privileges.
4. Implement transactionally atomic accept-or-replay behavior and deterministic request fingerprint versioning.
5. Implement outbox claiming/publishing with at-least-once delivery and idempotent consumer handling.
6. Implement operation lease renewal/reclaim with monotonically increasing fencing tokens and guarded state transitions.
7. Add explicit adapter capabilities for downstream idempotency and reconciliation; surface uncertain outcomes rather than retrying blindly.
8. Add concurrency, tenant/actor isolation, crash-window, revoked-membership, stale-worker, duplicate-delivery, and downstream-ambiguity tests.
9. Keep Supabase migrations unapplied, n8n inactive, and production deployment/merge gated on explicit approval.

## 5. Acceptance criteria before implementation is considered complete

- Same organization + actor + operation type + key + same fingerprint yields one operation and one outbox event.
- Reuse of that scoped key with a different fingerprint is rejected with a stable conflict response.
- Different actors and organizations cannot read or replay each other's operation result.
- Acceptance and outbox insertion commit atomically.
- Duplicate outbox delivery cannot duplicate a business effect when the downstream adapter supports idempotency.
- Expired leases can be reclaimed; stale fencing tokens cannot commit state or results.
- Crash after an external side effect is reconciled or reported as `UNKNOWN_OUTCOME`; no exactly-once claim is made without downstream support.
- Current membership and authorization are revalidated on every operation read/retry.
- All relevant tests pass in CI before any merge or deployment gate.

## 6. Safety boundary

This audit is documentation only. It does not modify or apply a Supabase migration, execute SQL, deploy a Worker, activate n8n, open or merge a pull request, or deploy production.
