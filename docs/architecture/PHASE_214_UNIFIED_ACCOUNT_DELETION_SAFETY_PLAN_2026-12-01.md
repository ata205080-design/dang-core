# Phase 214 — Unified Account Deletion Safety Plan

Date: 2026-12-01  
Branch: `feature/backend-architecture-alignment`  
Parent design: `1612e8a2d8c8881c6c19cb9f1e326023ab67a76a`  
Scope: unify identity pseudonymization, sensitive-payload redaction, approval policy, lease preflight, and deterministic resource ordering. Design/audit only.

## Executive decision

Account deletion remains **not safe to activate**. The current worker is explicitly disabled by default, and this phase preserves that state.

The source review confirms four implementation gaps that must be resolved together rather than as independent patches:
1. The executor sorts resource adapters alphabetically in both the adapter factory and executor constructor.
2. The current SQL redaction migration does not scrub the complete set of sensitive execution payloads.
3. Preflight checks selected active run-step/operation/outbox statuses but does not prove that every pending approval and every relevant lease/fencing record is settled.
4. Approval requester redaction currently auto-cancels a pending approval, conflicting with the documented Phase 210 rule that pending approvals block deletion until terminal.

## A. Unified policy decisions

### A1. Pending approvals

Default policy: **block account deletion while any approval requested by or assigned to the user is pending**.

Do not silently cancel approvals as a side effect of nulling requester/approver IDs. An explicit product/legal policy may later authorize cancellation, but that must be a separate reviewed decision and transition with its own audit event and tests.

Before identity redaction:
- every related approval must be terminal;
- preserve immutable decision/audit metadata;
- remove direct requester/approver identifiers only after the terminal-state gate passes;
- delete or redact execution snapshots according to the payload policy below.

### A2. Active operations and leases

Block deletion while any of these are unresolved:
- run or run-step in a non-terminal state;
- approval in a pending state;
- operation in an active/non-terminal state;
- operation execution lease held or requiring recovery;
- Durable Run lease/fencing state unresolved, including expired leases not yet reconciled;
- outbox delivery pending, processing, leased, or otherwise in flight;
- outbox dead-letter rows requiring explicit operator disposition, unless a separately approved retention policy defines them as terminal and safe.

A status column alone is insufficient. Preflight must inspect the authoritative lease row, owner/token/fencing generation, expiry, and corresponding business row under a consistent transaction/locking strategy. An expired lease is not automatically proof that the associated operation is safe to erase; it must first be reconciled to a terminal/recoverable state.

### A3. Payload retention and redaction

The implementation must explicitly inventory and process each of these stores:
- `agent_run_steps.input_snapshot`
- `agent_run_steps.output_snapshot`
- `approval_execution_payloads.execution_snapshot`
- `agent_operations.payload`
- `agent_operations.result`
- `agent_outbox.payload`
- `execution_idempotency.response`

Policy:
- Remove personal data, secrets, credentials, private message/document contents, and tool arguments/results that are not required for a legally approved audit record.
- Retain only minimal non-sensitive operational metadata and integrity fields required for audit/idempotency.
- Never delete or rewrite unrelated tenant records.
- Do not erase payloads while an operation, approval, lease, or outbox delivery remains unresolved.
- Define per-column redaction semantics; do not assume setting every JSONB column to `{}` is safe or compatible with consumers.
- Preserve cryptographic/integrity metadata only if its purpose and retention basis are documented.

## B. Explicit dependency execution plan

Replace alphabetical ordering with a reviewed immutable plan. Proposed high-level ordering:

1. `preflight_and_lock` — establish deletion fence; reject new work; inspect approvals, runs, operations, outbox, and leases.
2. `capture_inventory` — capture stable IDs/counts for every affected resource before attribution changes.
3. `tenant_ownership_handoff` — resolve organization ownership/last-owner and creator attribution; block if transfer is required.
4. `personal_and_org_conversation_cleanup` — process messages/conversations only after ownership and retention decisions.
5. `storage_ownership_cleanup` — verify object ownership and retention/handoff before delete.
6. `execution_payload_redaction` — scrub snapshots, payloads, and idempotency response data after all work is terminal.
7. `approval_and_operation_identity_redaction` — anonymize direct actor IDs while retaining terminal history and stable actor subject IDs.
8. `run_and_audit_attribution_redaction` — redact direct user attribution only after dependent run-step and payload cleanup.
9. `profile_and_settings_cleanup` — remove remaining personal profile/settings data after all FK dependents are resolved.
10. `verify_all_resources` — verify each captured resource and cross-resource invariants.
11. `auth_identity_finalization` — final irreversible identity deletion only after every prior step is verified.
12. `request_terminal_commit` — atomically mark the deletion request complete or provide recoverable reconciliation if Auth deletion succeeded but status commit failed.

This is a dependency plan, not authorization to reorder or mutate production resources. Before implementation, map every existing manifest key to exactly one step, document dependencies, and test the resulting topological order. Missing, duplicate, or cyclic dependencies must fail closed.

## C. Transaction and concurrency contract

- Acquire a per-user deletion fence before preflight and retain it through final verification.
- Every work-acceptance path must reject or serialize new operations once deletion is pending.
- Preflight and inventory must use a consistent snapshot or explicit row locks so new approvals/operations cannot appear between checks and mutation.
- Capture primary keys and immutable identity tuples before nulling any attribution column.
- Each resource mutation must be idempotent and compare affected count with the captured inventory under a documented concurrency policy.
- Verification must prove absence/redaction for the target identity and unchanged state for sampled or fully enumerated non-target records.
- If any step fails, stop before Auth finalization; persist a retry/manual-review state and retain enough audit metadata to recover safely.
- Never treat an expired worker lease as permission for a stale worker to continue; fencing token/generation must be checked at every mutation boundary.

## D. Required regression matrix

### Approval
- Pending requester approval blocks deletion.
- Pending approver assignment blocks deletion where policy requires.
- Pending approval without an active run-step still blocks.
- Terminal approved/rejected/expired/cancelled approvals retain history after identity anonymization.
- No implicit auto-cancellation occurs during identity redaction.

### Lease and work
- Active and expired-but-unreconciled run leases block.
- Active and expired-but-unreconciled operation leases block.
- Processing/leased outbox deliveries block.
- Dead-letter deliveries require explicit disposition.
- A new operation/approval racing with deletion is rejected or serialized by the deletion fence.
- A stale worker with an old fencing token cannot mutate after lease takeover.

### Payload privacy
- Each listed snapshot/payload/response store is scrubbed for the target user.
- Non-sensitive audit fields remain according to retention policy.
- Other users and tenants' payloads remain unchanged.
- Replay/idempotency remains correct after actor redaction using the Phase 213 actor subject contract.

### Ordering and recovery
- Exact dependency order is asserted.
- Missing/cyclic dependencies fail construction.
- A failure at each destructive step prevents later steps and Auth finalization.
- Retry after partial progress is idempotent.
- Crash after Auth deletion but before request completion is recoverable without repeating destructive operations.

## E. Implementation prerequisites and gates

1. Recover the seven missing baseline migrations byte-for-byte from a trusted source.
2. Reconcile all migration sources and dependencies; run strict baseline check.
3. Verify actual schema, FK, RLS, grants, and lease contracts against a disposable PostgreSQL 17 database.
4. Approve the pending-approval cancellation policy explicitly (default remains block).
5. Implement Phase 213 actor-subject contract and compatibility tests.
6. Implement payload redaction and complete preflight coverage.
7. Replace alphabetical execution with explicit dependency graph and tests.
8. Run full disposable PostgreSQL 17 migration replay and all SQL/Python regression suites.
9. Perform a separate security review and evidence gate.
10. Only after explicit user approval may a production plan be considered. This report does not authorize production changes.

## Verified source observations

- `apps/api/src/dang/privacy/adapters.py` sorts the manifest keys alphabetically.
- `apps/api/src/dang/privacy/worker.py` sorts adapters again and uses that order for inventory and mutation.
- `apps/api/src/dang/privacy/manifest.py` currently groups approval/operation identity, but has no explicit payload-redaction resource group.
- `20261201120000_dang_account_deletion_identity_redaction.sql` includes selected run-step/operation/outbox status preflight checks and approval/operation identity redaction; it does not cover the full sensitive-payload inventory listed above.
- The same migration contains a trigger that changes a pending approval to cancelled when its requester ID is nulled.
- The worker's `execution_enabled` default remains false.

## Safety boundary

No application code, SQL migration, database, secret, runtime, or deployment was changed in this phase. No canonical Supabase project was queried or mutated. No account-deletion worker was activated. The seven missing baseline sources remain a hard gate.

## Next phase

**Phase 215 — Recover and verify the authoritative seven baseline SQL sources.** Continue searching trusted GitHub history/branches/tags/objects and available verified backups. If no authoritative copy exists, request the originals from the user's trusted developer workspace. Do not reconstruct them.
