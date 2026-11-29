# DANG Operation Ledger and Transactional Outbox

## Purpose

This change introduces a durable business-operation identity and a transactional event-delivery record. It is separate from the gateway proof replay guard and from the legacy execution_idempotency table.

## Identity and fingerprint

The uniqueness scope is:

`(organization_id, actor_user_id, operation_type, idempotency_key)`

The request fingerprint is versioned and stored as a SHA-256 hex digest. The API adapter provides `canonical_operation_fingerprint`, which canonicalizes the organization, actor, operation type, and payload with stable JSON key ordering before hashing. Reusing the same scope with a different fingerprint version or digest returns `conflict`; an exact retry returns the existing operation state/result.

Acceptance additionally requires an active membership row for the supplied actor in the supplied organization. The operation payload is stored server-side and is not readable by `anon` or `authenticated`. Both new tables have RLS enabled, direct table privileges revoked for `anon`, `authenticated`, and `service_role`, and service-role-only RPC access. Operation and result JSON payloads are bounded to 64 KiB.

## Legacy dispatcher compatibility

The existing ToolDispatcher fingerprint now includes the authenticated actor as defense-in-depth. Its legacy `execution_idempotency` table still has the older organization-plus-key uniqueness constraint, so a different actor reusing that legacy key receives a conflict rather than an independent operation. The new operation ledger is the first persistence contract with the full actor-and-operation scoped uniqueness key.

## Atomic acceptance

`accept_agent_operation` inserts the operation row and its `agent.operation.accepted` outbox event in one PostgreSQL function transaction. If either insert fails, neither record commits. A duplicate request does not create another outbox event because the operation's scoped unique constraint is the acceptance gate.

## Delivery and execution

- `claim_agent_outbox` claims due pending events and expired processing leases using `FOR UPDATE SKIP LOCKED`.
- `complete_agent_outbox` acknowledges only the current, unexpired lease token.
- `fail_agent_outbox` returns the event to pending with a delay, or dead-letters it after the configured attempt limit (default 24 delivery attempts, leaving headroom beyond the operation's default 5 attempts). Repeated worker crashes are also bounded by `max_attempts` during the next claim sweep.
- `claim_agent_operation` acquires an operation lease before execution and increments a monotonic `lease_generation`.
- `renew_agent_operation_lease` extends only the current worker/token/generation lease.
- `complete_agent_operation` accepts a result only from the current unexpired token and generation.
- `reconcile_expired_agent_operations` quarantines expired running operations as `unknown_outcome`; they are **not automatically retried**, because an external side effect may already have happened before the worker crashed.
- `resolve_unknown_agent_operation` allows only an active owner/admin/manager to resolve an ambiguous result to a terminal state after checking the external system; it writes an audit event and does not permit blind retry.

Outbox delivery is at-least-once. A consumer must deduplicate by `operation_id` and must not equate event delivery with business-operation completion. External APIs should receive the same stable operation identifier as their idempotency key whenever supported. If an external provider cannot confirm whether a side effect occurred, the correct state is `unknown_outcome`, not blind retry or a false exactly-once claim.

## State model

- `accepted`: durably accepted and awaiting execution.
- `running`: claimed by one worker under a lease with a monotonically increasing generation.
- `succeeded`: terminal success.
- `retryable_failure`: known-safe retry after `next_attempt_at`.
- `final_failure`: terminal failure.
- `cancelled`: terminal cancellation.
- `unknown_outcome`: terminal hold requiring reconciliation because an external outcome is ambiguous.

## Integration boundary

This commit adds the SQL contract, a typed `SupabaseOperationLedger` adapter, and an `OperationOutboxWorker` that claims events, claims fenced operations, renews long-running operation leases, runs an injected handler, schedules known-safe retries, validates handler result shapes, and quarantines ambiguous handler failures. If the worker loses its fencing lease after invoking a handler, it acknowledges rather than redelivers the event; the current lease owner or expired-operation reconciler remains authoritative. Unit tests cover the adapter and worker. It deliberately does **not** silently switch the current synchronous `ToolDispatcher` to enqueue-only behavior: doing so without a running, monitored outbox consumer would accept requests that never execute. The existing dispatcher remains on its current execution-persistence path until a separately reviewed worker/consumer integration is implemented and tested end-to-end.

The adapter and worker are not wired into the production runtime or a scheduled process yet. A production deployment still needs an explicitly configured worker process, handler registry, monitoring/alerting, and operational reconciliation for dead-letter events. No workflow is activated and no external side effect is invoked by this change.

## Required validation and rollout

1. Run `pytest tests/test_operation_ledger.py tests/test_tool_dispatcher_durable.py tests/test_supabase_execution_persistence.py`.
2. Run the full Python quality suite and SQL migration replay against a disposable PostgreSQL/Supabase instance.
3. Add integration tests for concurrent acceptance, rollback atomicity, duplicate outbox delivery, lease expiry, stale-worker completion, retry scheduling, and ambiguous external outcomes.
4. Recover the exact canonical baseline migration sources and replay the full migration chain on disposable and staging projects.
5. Obtain explicit approval before applying this migration to canonical Supabase or activating any n8n workflow.

This file and the migration are repository artifacts only; they do not prove that the migration has been applied or that the new worker flow is live.

## Lease clock semantics

All lease acquisition, renewal, completion, expiry, and outbox-delivery fencing functions use PostgreSQL `clock_timestamp()` rather than transaction-start `now()`. This ensures the lease boundary is evaluated against wall-clock time after any row-lock wait; a transaction that began before expiry cannot use its stale transaction timestamp to renew or complete work after the lease has expired. Table timestamp defaults and retry scheduling also use wall-clock time in this migration.
