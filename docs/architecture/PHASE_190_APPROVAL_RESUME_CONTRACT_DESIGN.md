# Phase 190 — Approval Resume Contract Design

Date: 2026-12-01
Baseline: `243a3e9b83f7414367f6e8b0b1590d6d57ebf374`
Scope: design only; no runtime or SQL changes.

## 1. Verified baseline

- PR #7 remains open, Draft, unmerged; base is `feature/dang-core-google-audio-integration`, head is `feature/backend-architecture-alignment`.
- All six GitHub check-runs on baseline commit completed successfully: two Python test runs, two Squid runtime runs, PostgreSQL Durable Run contract, and RTDN ordering. This confirms CI for this commit only.
- AgentCore `handle()` still creates a random in-memory Harness run ID. It does not call `create_or_get_run`, `claim_run`, or `suspend_run`.
- `SupabaseExecutionPersistence` already exposes durable run identity, claim, suspend, generic resume, lease renewal/release, and completion operations.
- Generic SQL `resume_agent_run` permits only `waiting_for_user` and `paused`; approval-waiting is deliberately excluded.
- Existing dispatcher approval snapshot checks bind tenant, requester, tool/version, arguments, original request identity and idempotency key.
- Seven historical canonical baseline migration SQL files remain absent. No SQL changes are authorized until their exact originals are recovered and the complete migration chain is validated.

## 2. Required design boundary

Approval resume is a separate, privileged transition. It must not be implemented by weakening `resume_agent_run`, by changing the generic Harness `resume_run()` rejection, or by accepting a transport retry request ID as the original operation identity.

## 3. Ordered lifecycle contract

### A. Initial durable execution
1. Derive a canonical request fingerprint from immutable, non-secret request inputs.
2. Call `create_or_get_run` with server-authenticated organization and actor identity plus the stable request ID.
3. Treat conflict/forbidden/not-found as terminal fail-closed outcomes; never invent a run ID.
4. Claim the run and require an acquired lease with a fresh fencing token.
5. Persist a versioned checkpoint before any externally visible side effect. Checkpoint must include the validated plan envelope, ordered steps, completed-step records, current step, counters/policy, and request/run identity. Do not persist credentials, access tokens, raw secrets, or unbounded model context.
6. Before each side effect, persist the exact pending operation identity and idempotency key; after confirmed effect, persist the result/effect observation before advancing.

### B. Approval suspension
1. Dispatcher creates or retrieves the authoritative approval request and immutable execution snapshot.
2. AgentCore verifies the returned approval ID and binds it to the exact pending plan step and original operation identity.
3. Build a bounded checkpoint containing the plan, step ordering/progress, pending step ID, approval ID, original request ID, tenant, actor/requester, tool ID/version, canonical arguments digest, original idempotency key, approval snapshot fingerprint/version, and Harness counters/policy.
4. Call the existing atomic `suspend_run` RPC using the current lease token and next checkpoint/snapshot versions.
5. Only after the RPC succeeds return `awaiting_approval`. On false, timeout, lease loss, or ambiguous outcome, do not claim suspension succeeded; reload durable state and fail closed/reconcile.
6. Generic claim must not claim approval-waiting runs; generic resume must continue to reject them.

### C. Approval decision
1. Authenticate the approver from server-side request identity; never accept approver identity or tenant from model output or untrusted payload.
2. Check active organization membership and an explicit permission policy for approving this specific operation. Apply separation-of-duties rules where configured.
3. Make the decision idempotent and immutable; record actor, decision, timestamp, approval ID, and audited reason. A second conflicting decision must fail.
4. Rejected, expired, revoked, missing, or unknown states never execute.

### D. Dedicated approval resume gate
1. Load the durable run and checkpoint under tenant scope and verify actor/request identity.
2. Reload the authoritative approval record and immutable execution snapshot from persistence; never trust a checkpoint's claim that approval is approved.
3. Compare every bound field: approval ID, tenant, requester, authorized approver decision, tool ID/version, canonical arguments, original request ID, original idempotency key, snapshot fingerprint/version, pending step ID, and checkpoint version.
4. Obtain a fresh lease/fencing token through one atomic database transition that validates the approved decision and checkpoint version, updates the run from `waiting_for_approval` to `running`, and records a stable resume idempotency key/audit event. This must be a dedicated approval-gate RPC, not generic `resume_agent_run`.
5. Concurrent or duplicate attempts: exactly one transition may acquire execution. Replays return the same durable outcome only when all identity fields match; otherwise return conflict/lost.
6. Restore and validate the checkpoint under the new lease. Execute only the exact approved pending operation with the original idempotency key. Do not re-plan or silently mutate the approved arguments.
7. Record the operation outcome and checkpoint atomically where possible; continue subsequent steps in original order, persisting progress and verifying external effects before retrying uncertain outcomes.

## 4. Required new contracts (design names; not yet implemented)

- `approve_agent_operation`: authoritative, tenant-scoped, immutable/idempotent decision transition.
- `resume_approved_agent_run`: dedicated atomic approval gate; validates approval + immutable snapshot + checkpoint + actor/tenant/request + versions; issues fresh lease and stable resume identity.
- Python adapter methods with strict typed result enums and validation; unknown outcomes are errors, never implicit success.
- AgentCore dependencies must be injected explicitly; no hidden global client, service-role key in user context, or model-controlled identity.
- A versioned Pydantic checkpoint schema with `extra="forbid"`, strict size bounds, secret-key rejection, and explicit schema version.

These are proposed contracts, not claims that the RPCs currently exist. The existing generic resume RPC remains unchanged.

## 5. Mandatory test matrix before wiring AgentCore

1. Happy path: approval → dedicated gate → fresh lease → exact pending operation → remaining plan steps.
2. Crash after suspend commit but before API response; reload returns same waiting checkpoint.
3. Crash after approval decision but before resume response; retry is idempotent.
4. Crash after lease acquisition but before execution; lease expiry/reclaim does not duplicate side effect.
5. Crash after external effect but before checkpoint; provider-neutral effect observation/reconciliation prevents blind replay.
6. Two concurrent approvers/resume workers; only one decision/lease/execution wins.
7. Wrong tenant, requester, approver, run, request ID, approval ID, step ID, tool/version, args, digest, snapshot version, checkpoint version, or idempotency key all fail closed.
8. Pending/rejected/expired/revoked/missing/unknown approval states never execute.
9. Stale/expired lease token and stale checkpoint fencing never execute.
10. Generic `resume_agent_run` and Harness `resume_run()` continue to reject approval waits.
11. Checkpoint rejects credentials/secrets, oversized JSON, unknown fields, malformed plan/step references, and inconsistent completed-step history.
12. All test cases run against disposable PostgreSQL 17 with full canonical baseline + feature migrations, not production.

## 6. Implementation order and gates

1. Recover all seven baseline SQL files byte-for-byte from original workspace or verified backup.
2. Verify baseline checksums/history and run strict migration-baseline gate.
3. Reconcile the full migration chain on disposable PostgreSQL 17; do not apply to canonical Supabase.
4. Implement and test checkpoint schema/serialization in Python without wiring execution.
5. Implement approval decision persistence and immutable decision tests.
6. Implement dedicated atomic approval-resume SQL/RPC and PostgreSQL concurrency/fencing tests.
7. Implement Python persistence adapter and unit/contract tests.
8. Wire AgentCore durable run creation/claim/checkpoint/suspension/resume behind explicit configuration, preserving current safe fallback behavior until integration tests pass.
9. Run crash/replay/concurrency/security/effect-observation suites and full CI on the exact candidate SHA.
10. Review PR and release gates. Production migration, deployment, merge, or enabling durable AgentCore execution requires separate explicit authorization.

## 7. Explicit non-goals

- No changes to generic approval rejection behavior.
- No removal or relaxation of request-ID, tenant, actor, snapshot, idempotency, or lease-fencing checks.
- No direct AgentCore-to-Durable-Run wiring in this phase.
- No migration reconstruction from live schema.
- No production database, deployment, merge, or external side effect.

## Exit status

**Phase 190 design complete; implementation is gated on byte-for-byte recovery of the seven baseline migrations and PostgreSQL 17 full-chain validation.**
