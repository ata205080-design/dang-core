# Phase 182 — Approval-aware Durable Resume contract design

Date: 2026-12-01
Branch: `feature/backend-architecture-alignment`
PR: #7 (Draft; base branch unchanged)

## Objective

Define the smallest safe server-side contract that resumes one exact pending AgentCore step after a separately authorized approval. This phase is a design artifact only. It deliberately does not add SQL, RPCs, runtime wiring, or client-controlled resume inputs because the seven authoritative historical baseline migrations remain unavailable and the full database chain has not been replayed on PostgreSQL 17.

## Non-goals

- Do not connect AgentCore to Durable Run.
- Do not route `waiting_for_approval` through generic resume.
- Do not regenerate the plan, re-run completed steps, or rebuild tool arguments.
- Do not trust approval IDs, hashes, plan data, arguments, or tenant identifiers supplied by a client.
- Do not execute a tool in the HTTP request that records the approval decision.
- Do not alter production schema, migration history, provider configuration, deployment, or worker activation.

## Authoritative persisted envelope

The durable checkpoint must contain a versioned, server-authored envelope with these logical fields:

| Field | Requirement |
|---|---|
| envelope_version | Explicit supported schema version |
| run_id, organization_id | Exact durable run and tenant identity |
| actor_user_id, request_id | Original initiating actor and request |
| plan_id, plan_fingerprint | Immutable plan identity and canonical digest |
| ordered_steps | Ordered step IDs and dependency edges; completed step references/results only |
| pending_step_id | Exactly one step awaiting approval |
| tool_id, tool_version | Exact registered tool identity/version |
| approval_id | Approval record created for this exact execution |
| approval_fingerprint | Fingerprint bound to tenant, requester, request, tool/version and arguments |
| execution_snapshot_ref | Server-only reference to the immutable approved execution payload |
| execution_snapshot_hash | Digest of the canonical authoritative payload |
| original_idempotency_key | Original tool invocation idempotency key; never replace on resume |
| checkpoint_version | Monotonic checkpoint revision |
| created_at | Server timestamp |

The service-only execution payload remains in the existing protected approval persistence boundary. The checkpoint must not duplicate secrets or make the payload readable to ordinary tenant clients. Hashing is an integrity aid, not authorization and not a substitute for re-reading the authoritative payload.

## Proposed server-side transition

A future database contract should implement one atomic operation, conceptually named `resume_approved_agent_run`. The final name, arguments, SQL signature, and grants must be selected only after the authoritative baseline and dependent migration chain have been recovered and replayed.

Inputs should be limited to:
- run identifier;
- approval identifier;
- caller's authenticated identity/context;
- a caller-supplied resume idempotency key;
- expected checkpoint revision (optimistic concurrency hint).

The database/service must derive tenant, original actor, request, plan, pending step, tool/version, approval state, and execution snapshot from authoritative records. Caller-supplied values must never override those records.

Within one transaction, the contract must:
1. Lock the durable run, checkpoint, and approval records in a deterministic order.
2. Verify tenant scope and that the run is suspended specifically for approval.
3. Verify the checkpoint revision and envelope schema/integrity.
4. Verify the approval is approved, unexpired, not revoked, and belongs to the exact requester/request/run/pending step/tool/version/fingerprint.
5. Verify the approver differs from the requester and remains authorized for the approval action under current policy.
6. Load the protected execution snapshot and compare its canonical content and digest with the persisted envelope and approval record.
7. Enforce idempotency: same key + same canonical request returns the prior accepted resume; same key + different request is a conflict; a different key cannot create a second active resume for the same approval/pending step.
8. Acquire a fresh run lease with a new fencing token/generation; never reuse the pre-suspension lease.
9. Atomically transition the run to its resumable/running state, append the approval-resume audit event, and enqueue exactly one durable continuation/outbox event.
10. Return only a non-sensitive accepted/replayed status and identifiers.

If any check fails, the transaction must make no executable transition and enqueue no continuation.

## Execution and crash semantics

- The worker must load the authoritative envelope and approved execution payload from server-side persistence.
- It must verify the fresh run fence and checkpoint revision immediately before dispatch.
- It must execute only the named pending step, using the original idempotency key and the immutable approved arguments.
- It must persist the step result and next checkpoint under the current fence before advancing.
- Previously completed steps must not be re-executed.
- If an external side effect may have occurred but its result cannot be proven, mark the operation/run `unknown_outcome` and quarantine it for explicit reconciliation. Never mint a new idempotency key to force a retry.
- A duplicate outbox delivery must be harmless: terminal or already-claimed continuation is acknowledged without a second tool execution.
- A stale worker must be unable to persist a result or advance the checkpoint.

## Audit evidence

The append-only event should link:
- organization, run, original actor, original request;
- approval ID and approver identity;
- plan ID, pending step ID, tool ID/version;
- checkpoint revision and execution snapshot digest;
- resume idempotency key (store a safe digest if raw keys are sensitive);
- new lease generation/fence identifier;
- decision timestamp and outcome.

Do not place tool arguments, credentials, access tokens, or sensitive tool results in the audit event.

## Required fail-closed cases

Reject without scheduling execution when:
- approval is pending, rejected, expired, revoked, or no longer authorized;
- requester and approver are the same identity;
- tenant, actor, request, run, plan, step, tool, version, or fingerprint differ;
- checkpoint is absent, malformed, oversized, unsupported, or stale;
- protected execution payload is missing or differs from the approved snapshot;
- run is not in the exact approval-wait state;
- lease acquisition/fencing fails;
- audit or outbox insertion cannot commit atomically;
- idempotency key is reused with a different request;
- another continuation is already active for the same pending step.

## Test matrix required before implementation is accepted

### SQL / PostgreSQL 17
1. Happy-path approved resume changes state and writes one audit and one outbox event atomically.
2. Pending/rejected/expired/revoked approval produces no state change and no outbox event.
3. Same requester/approver is rejected.
4. Cross-tenant and mismatched actor/request/run/plan/step/tool/version/fingerprint are rejected.
5. Mutated checkpoint and mutated protected payload are rejected.
6. Same idempotency key and same request replays the original response.
7. Same idempotency key and different request conflicts.
8. Concurrent resume calls produce exactly one accepted continuation.
9. Old lease token/generation cannot execute or persist after resume.
10. Transaction failure between audit/outbox/state writes rolls back all writes.
11. RLS and grants prevent anon/authenticated users from calling service-only transition or reading protected payload.
12. No secret-bearing payload is returned by status or replay APIs.

### Python / AgentCore
1. AgentCore writes the exact pending plan step and approval identity into the durable checkpoint before returning the approval wait.
2. Resume never invokes generic resume for `waiting_for_approval`.
3. Resume does not re-plan or mutate approved arguments.
4. Only the approved pending step is dispatched.
5. Completed steps remain completed and are not replayed.
6. Duplicate delivery and duplicate HTTP requests do not execute twice.
7. Stale checkpoint/fence and approval drift fail closed.
8. Cancellation and ambiguous external outcomes become `unknown_outcome`.
9. Sensitive payloads never enter logs, audit records, or user-facing status responses.

### End-to-end / fault injection
- Crash before atomic resume commit.
- Crash after commit but before worker claim.
- Crash after claim but before tool invocation.
- Crash during external invocation with unknown outcome.
- Crash after external success but before durable result persistence.
- Crash after durable result persistence but before outbox acknowledgement.
- Concurrent approver/worker and stale worker races.

## Migration and release gate

1. Recover all seven original baseline SQL files from the original workspace or a verified backup. Do not reconstruct them from schema snapshots.
2. Verify their hashes/source provenance and reconcile the migration ledger without changing Production.
3. Replay the complete ordered migration chain on disposable PostgreSQL 17.
4. Run all existing Durable Run, approval, operation-ledger, RLS/grant, and concurrency SQL tests.
5. Implement the approval-specific migration/RPC only after the replay is green and the schema dependencies are understood.
6. Add Python regression tests and execute pytest/Ruff.
7. Perform fault-injection and end-to-end tests with a disposable environment.
8. Only after all gates pass, separately request approval to wire AgentCore to Durable Run. Production migration, deployment, and PR merge remain separate explicit approvals.

## Exit status

**Phase 182 design is complete as a source-controlled specification. The feature is not implemented or validated.** The blocking prerequisite remains recovery of the seven authoritative baseline migration sources. Generic Durable Run resume remains prohibited for approval waits.
