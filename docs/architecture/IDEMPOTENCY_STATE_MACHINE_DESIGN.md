# DANG Idempotency State Machine — Design Gate

Status: DESIGN ONLY. No database migration, production deployment, n8n activation, or workflow side effect is authorized by this document.

## 1. Decision

Separate **gateway proof replay protection** from **business-operation idempotency**.

- Cloudflare Gateway + Durable Object: authenticate/verify the signed envelope and prevent reuse of a proof/JTI within its validity window.
- FastAPI Agent Core: own the lifecycle of a business operation and its durable result.
- Supabase/Postgres: proposed durable source of truth for operation records and transactional outbox, subject to a separately approved migration.
- n8n: orchestrate work only after the Agent Core has durably accepted the operation. It must not be the authority for idempotency state.

A replay-protection record is not an operation result. Consuming a JTI must never be treated as proof that the business operation completed.

## 2. Idempotency identity

Require a caller-provided idempotency key for every side-effecting operation.

Unique scope:
`(organization_id, actor_user_id, operation_type, idempotency_key)`

Also persist a SHA-256 request fingerprint computed from a versioned canonical representation of the validated request. Do not hash arbitrary raw JSON bytes: key order and equivalent encodings must not change the fingerprint.

Rules:
1. Same scope + same key + same fingerprint: return the existing operation state; if completed, return the stored response.
2. Same scope + same key + different fingerprint: reject with HTTP 409 `IDEMPOTENCY_KEY_REUSED`.
3. Different organization or actor: distinct scope; never disclose another tenant's operation or result.
4. Missing key on a side-effecting operation: reject before enqueue.
5. Re-authenticate and re-check current organization membership/role on every retry/read. A stored result is not an authorization grant.

## 3. Durable states

- `ACCEPTED`: operation row and outbox event committed atomically; not yet claimed.
- `RUNNING`: worker claimed it with a lease and monotonically increasing fencing token.
- `SUCCEEDED`: terminal; response/result reference and completion timestamp stored.
- `RETRYABLE_FAILURE`: attempt failed safely; eligible for controlled retry after backoff.
- `FINAL_FAILURE`: terminal failure; stable error code stored.
- `CANCELLED`: terminal only if cancellation is confirmed before irreversible side effects.

Transitions:

`ACCEPTED -> RUNNING`
`RUNNING -> SUCCEEDED | RETRYABLE_FAILURE | FINAL_FAILURE`
`RETRYABLE_FAILURE -> RUNNING`
`ACCEPTED -> CANCELLED`

An expired RUNNING lease may be reclaimed only by incrementing the fencing token. Every state/result write must compare the current fencing token so a stale worker cannot overwrite a newer attempt.

## 4. Atomic acceptance and outbox

In one database transaction:
1. Validate tenant, actor, role, operation type, and request fingerprint.
2. Insert the operation row under the unique idempotency constraint.
3. If it already exists, compare fingerprint and return its current state/result.
4. Insert exactly one outbox event referencing the operation.
5. Commit.

A dispatcher publishes outbox events at least once. Consumers must be idempotent by operation ID. Do not publish to n8n before the transaction commits.

## 5. Execution and recovery

- Claim work atomically; set lease expiry, attempt count, and fencing token.
- Execute only after claim succeeds.
- Renew leases for long-running work.
- On process crash, expired leases become eligible for reclaim.
- Before retrying an external side effect, consult the downstream adapter's idempotency capability.
- Pass a stable operation ID/idempotency key to providers that support it.
- For a downstream system without idempotency or transactional coordination, do not claim exactly-once execution. Use reconciliation/compensation and surface an explicit `UNKNOWN_OUTCOME` state where the side effect may have happened but its result is unknown.

Exactly-once effects across independent systems cannot be guaranteed by a local database transaction alone.

## 6. API behavior

- First accepted request: `202 Accepted` with operation ID and status URL.
- Existing operation still running: `202 Accepted` with the same operation ID.
- Existing successful operation: return the stored result (or a stable result reference) without re-execution.
- Same key, changed fingerprint: `409 Conflict`.
- Retryable failure: return the stable operation status; retry is scheduled/claimed by policy, not by blindly re-running the HTTP handler.
- Unauthorized or cross-tenant lookup: deny without leaking whether another tenant's key exists.

Use `Cache-Control: no-store` for sensitive operation responses. Avoid logging bearer tokens, raw credentials, or full sensitive payloads.

## 7. Data model proposal (NOT MIGRATED)

Proposed `agent_operations` fields:
- `id` UUID primary key
- `organization_id`, `actor_user_id`
- `operation_type`, `idempotency_key`
- `request_fingerprint`, `fingerprint_version`
- `status`, `attempt_count`, `max_attempts`
- `lease_owner`, `lease_expires_at`, `fencing_token`
- `result_json` or protected `result_reference`
- `error_code` (sanitized), `created_at`, `updated_at`, `completed_at`

Unique constraint:
`UNIQUE (organization_id, actor_user_id, operation_type, idempotency_key)`

Proposed `agent_outbox` fields:
- `id`, `operation_id`, `event_type`, `payload_version`
- `available_at`, `published_at`, `attempt_count`, `last_error_code`, timestamps

Unique constraint on the outbox event identity to prevent duplicate enqueue. RLS must enforce organization isolation; writes should be mediated by narrowly scoped server-side functions/service code, never browser-supplied tenant identity alone. Exact grants and RLS policies require a separate security review.

## 8. Required acceptance tests

1. Same key + same payload concurrently submitted N times: exactly one operation and one outbox event.
2. Same key + different payload: 409; no second event.
3. Same key across different organizations: isolated records and no cross-tenant reads.
4. Same key across different actors: follow documented scope; no result leakage.
5. Crash after transaction commit but before publish: outbox dispatcher eventually publishes.
6. Crash after claim but before side effect: lease expires and safe reclaim occurs.
7. Crash after side effect but before result commit: adapter idempotency/reconciliation prevents duplicate effect or returns UNKNOWN_OUTCOME.
8. Stale worker with old fencing token cannot commit result.
9. Completed operation retry returns stored result and performs zero new side effects.
10. Revoked membership cannot read a previously stored result.
11. Expired/replayed Gateway proof is rejected independently of business operation state.
12. n8n duplicate delivery does not cause duplicate business effects.

## 9. Rollout gates

- Implement and test in an isolated branch/environment first.
- Add migration only after explicit approval; no direct production schema changes.
- Keep n8n workflow inactive during tests.
- Run unit, concurrency, crash-recovery, RLS, and end-to-end tests.
- Require green CI and evidence for each acceptance test.
- Do not merge or deploy production until the user explicitly approves the final gate.

## 10. Current boundary

This document is a design artifact only. It does not assert that the proposed tables, API states, worker leases, outbox, or recovery behavior currently exist. The existing Gateway replay guard remains a separate proof-replay control.
