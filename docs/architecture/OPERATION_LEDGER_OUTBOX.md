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
5. Obtain explicit approval before applying this migration to canonical Supabase or activating any external integration provider workflow.

This file and the migration are repository artifacts only; they do not prove that the migration has been applied or that the new worker flow is live.


## Runtime follow-up — accepted external execution references (2026-11-30)

- The optional runtime factory now composes the ledger, trusted tool-operation handler, and outbox worker when DANG_OPERATION_WORKER_ENABLED is explicitly enabled; the internal run-batch endpoint also requires its separate configured worker key. This is opt-in wiring, not evidence that a worker or scheduler is active in production.
- When the downstream dispatcher reports ACCEPTED, the handler keeps the operation in the conservative unknown_outcome hold state (acceptance is not completion) and now persists external_execution_id in the operation result when the provider supplied one. It does not retry the side effect.
- This preserves the external reference for status inspection/manual reconciliation. Automated polling/reconciliation of that provider execution is not yet connected to this operation worker path.
- Added a regression test for accepted provider work with an execution ID. Source/test read-back only; automated execution remains unverified.


## Lease and result-boundary hardening (2026-11-30)

- The SQL completion and manual unknown-outcome resolution RPCs recursively reject result objects containing credential-like keys (including nested objects and arrays). The private helper is not directly executable by API roles; it is called inside the definer RPCs. This is a key-name guard, not content-based secret detection.
- An operation left in `running` without a lease expiry is treated as an ambiguous outcome and quarantined. Both direct claim recovery and the periodic expired-operation reconciler include this malformed-but-possible state; it is never returned to the execution queue.
- The worker validates the claimed operation/tenant/worker identity, lease fencing token and generation, and a timezone-aware expiry with scheduling headroom before invoking the handler.
- The Supabase adapter rejects renewed lease timestamps that are naive or already expired. This prevents a malformed renewal response from being treated as continued ownership.
- SQL regression cases cover nested sensitive result keys on both result-writing RPCs and a running operation with all lease fields cleared. Python regression cases cover invalid claimed lease metadata and invalid renewed expiry values.
- These source changes have been read back from the feature branch. SQL replay and Python test execution are still unverified; the migration has not been applied to any database.


## PostgreSQL concurrency verification (2026-11-30)

- Added `scripts/test_operation_ledger_concurrency.py`, intended only for the disposable PostgreSQL service used by CI. It uses independent `psql` processes and short-lived test triggers to force transaction overlap; it does not simulate concurrency with sequential SQL statements.
- Concurrent duplicate acceptance must return one `accepted` and one `replayed` response with the same operation ID, and leave exactly one operation row plus one accepted outbox event.
- Concurrent operation claims must yield exactly one `acquired` lease and one `not_claimable` response; the persisted attempt and lease-generation counters must both remain one.
- Concurrent outbox claims must yield the single event to exactly one worker, with the other worker receiving no event; the delivery attempt counter must remain one.
- The CI workflow invokes this script after the operation-ledger migration and SQL contract test. The script creates and removes its own tenant/user fixtures and test triggers.
- This is source-level test coverage only until a GitHub Actions runner actually starts the job and the PostgreSQL replay completes. Do not run against canonical Supabase or production.


## External side effect / result-persistence failure (2026-11-30)

- Added a disposable PostgreSQL regression case that simulates a handler having completed an external action while the operation-result UPDATE fails inside PostgreSQL. The failed transaction must leave the operation in `running`; after lease expiry, reconciliation moves it to `unknown_outcome`, and the stale lease token/generation cannot commit success.
- Added a Worker unit regression case where `complete_operation` raises after the handler returns success. The exception propagates; the Worker does not acknowledge or reschedule the outbox event, preventing a blind handler replay. The existing operation lease is left to expire and be reconciled as ambiguous.
- Existing SQL coverage also verifies that an expired operation is quarantined and a stale worker cannot complete after reconciliation. No operation lease takeover is allowed for an ambiguous external side effect.
- These tests are authored but not executed successfully yet; CI has not provided a runner step log. The SQL test runs only in the disposable CI PostgreSQL database and must not be pointed at canonical Supabase.


## Native FastAPI polling schedule

The operation outbox can now be polled by an opt-in APScheduler job hosted inside the FastAPI application. The scheduler only triggers `OperationOutboxWorker.run_once`; the durable queue, operation state, retry timing, and lease fencing remain in Supabase/PostgreSQL. APScheduler's in-memory interval job is not the business queue and does not replace the database outbox.

Configuration:
- `DANG_OPERATION_WORKER_ENABLED=true` constructs the worker (still disabled by default).
- `DANG_OPERATION_SCHEDULER_ENABLED=true` starts the in-process scheduler during FastAPI lifespan.
- `DANG_OPERATION_SCHEDULER_INTERVAL_SECONDS` defaults to 5 and is bounded to 1–300.
- `DANG_OPERATION_SCHEDULER_BATCH_SIZE` defaults to 25 and is bounded to 1–100.
- The scheduler job uses `max_instances=1`, coalescing, and bounded misfire handling. It is stopped during FastAPI shutdown.
- The existing authenticated manual `POST /internal/operations/run-batch` endpoint remains available for controlled maintenance.

The scheduler is opt-in and does not activate itself in any deployment. Multiple scheduler instances may poll, but the database's `FOR UPDATE SKIP LOCKED` claims and operation lease fencing remain the execution authority; deploy only the intended worker capacity and monitor queue age, retries, dead letters, and `unknown_outcome` operations. Do not enable the worker against canonical Supabase until the missing historical baseline migration sources and the operation-ledger migration deployment gates are resolved.

external integration provider remains an optional provider adapter. It is not required for API, MCP, or explicitly registered local tools, and it is not the scheduler or source of truth.


## Manager-authenticated unknown-outcome resolution API (2026-11-30)

- Added `POST /v1/operations/{operation_id}/resolve` to the native FastAPI operations API.
- The endpoint requires a verified bearer identity and an active `owner`, `admin`, or `manager` membership in the supplied organization. The resolver user ID is always taken from the verified identity, never from the request body.
- Only terminal resolutions (`succeeded`, `final_failure`, or `cancelled`) are accepted. A non-unknown operation returns HTTP 409; unauthorized roles return HTTP 403.
- The endpoint delegates to the service-role RPC, which independently rechecks manager membership, tenant scope, unknown-outcome state, result-size/sensitive-key constraints, and writes the audit event in the same database transaction.
- Added endpoint tests for manager success, operator denial, inactive membership, already-resolved conflict, and missing bearer authentication.
- These changes are committed to the feature branch. Python execution and CI runner completion remain unverified; this does not authorize a production resolution or database change.
