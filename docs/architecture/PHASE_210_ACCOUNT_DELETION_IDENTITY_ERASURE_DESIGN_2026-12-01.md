# Phase 210 — Account Deletion Identity Erasure Policy and Remediation Design

Date: 2026-12-01  
Design branch: `feature/backend-architecture-alignment`  
Parent source head: `08e8de93923c234c20e111fb2fc7674ada0bb91a`  
Status: **DESIGN ONLY — implementation blocked pending authoritative baseline recovery**

## 1. Objective

Define a safe, testable policy for preserving tenant-owned operational history while erasing a departing user's direct identity references. This phase does not change application code, SQL, database state, credentials, worker settings, or deployment configuration.

## 2. Confirmed source contracts

### Approval history

- `approval_requests.requester_id` and `approver_id` are referenced by the approval creation, decision, inbox, and approved-execution snapshot RPCs.
- `decide_approval_request` prevents self-approval by comparing the authenticated actor with `requester_id`.
- `get_approved_approval_execution_snapshot` requires the original requester and a non-null approver.
- `approval_execution_payloads.execution_snapshot` contains the exact tool inputs needed for continuation and is service-role-only.
- The authoritative original `approval_requests` table definition is not present in the tracked migration sources because one of the seven baseline SQL files is missing. Nullability, exact FK constraint names, and complete check constraints must not be guessed.

### Durable operation history

Migration `20261129100000_dang_operation_ledger_transactional_outbox.sql` defines:
- `agent_operations.actor_user_id` as NOT NULL with `ON DELETE RESTRICT`;
- idempotency uniqueness scoped by organization, actor, operation type, and idempotency key;
- operation payload and result JSON;
- `agent_outbox.payload`, which currently embeds `actor_user_id`;
- worker claim responses that expose the actor ID and payload.

Simply nulling `actor_user_id` would violate the current NOT NULL constraint and would weaken idempotency uniqueness if the existing unique key were changed naively.

## 3. Chosen data-retention policy

| Data | Policy | Reason / gate |
|---|---|---|
| Approval requester/approver direct user IDs | Null/anonymize after all pending approvals are terminal | Preserve decision history without direct Auth identity |
| Approval execution snapshot | Delete after the approval is terminal and continuation is no longer possible | Contains exact tool arguments and potentially personal data |
| Approval status, organization, tool key/version, fingerprint, timestamps | Retain | Operational/audit history; do not retain direct identity |
| Operation actor direct user ID | Null/anonymize after operation reaches a terminal state | Remove direct identity reference |
| Operation actor subject key | Retain as random, non-reversible pseudonymous key | Preserve idempotency scope and audit grouping without retaining Auth user ID |
| Operation payload/result | Replace with minimal redacted object after terminal state | Prevent personal data retention in execution content |
| Outbox payload | Remove actor ID and redact content after delivery/dead-letter terminal state | Outbox must not remain a second identity store |
| Run-step input/output snapshots | Redact after run is terminal and the user-to-run inventory has been captured | Preserve run structure while removing personal execution content |
| Execution idempotency response | Redact after associated execution is terminal | Response may contain personal or tool output |
| Audit events | Retain event facts; null direct actor ID and redact identifying details | Preserve accountability without direct identity |

This is a technical retention design, not a claim of legal compliance. Any legally required retention exception must be separately documented and access-restricted.

## 4. Identity pseudonymization design

Introduce a server-only identity map, conceptually:

- `account_deletion_actor_subjects.user_id`: unique FK to `auth.users`, deleted with the Auth identity;
- `account_deletion_actor_subjects.subject_key`: randomly generated UUID, unique and not derived from the user ID.

For each durable approval or operation actor reference, store both:
- nullable direct identity UUID, while the account is active;
- immutable random subject key, for retained history and idempotency.

For `agent_operations`:
1. Backfill one random subject key per distinct existing actor.
2. Preserve the existing uniqueness semantics by replacing actor-ID idempotency scope with `(organization_id, actor_subject_key, operation_type, idempotency_key)`.
3. Update `accept_agent_operation` to resolve the subject key from the server-verified actor identity map inside the trusted RPC; do not accept a subject key from the model or client.
4. Only after terminal-state verification, null the direct actor ID and redact payload/result.
5. The user-to-subject mapping is removed during account deletion; the random key remains without a reverse mapping.

For `approval_requests`, add corresponding requester/approver subject keys and allow the direct IDs to become nullable only after the authoritative table definition and all constraints have been recovered. Pending approvals must block deletion until decided or expired; never make a pending approval eligible for approval after its requester ID has been erased.

The random subject key remains pseudonymous data and must itself be protected by tenant RLS and service-only write access.

## 5. Required deletion dependency order

The deletion executor currently sorts resource keys alphabetically. This is not a valid dependency model for the expanded data graph. Before implementation, replace implicit alphabetical ordering with a reviewed dependency graph and assert it in tests.

Required high-level sequence:

1. **Preflight:** reject deletion while there are pending approvals, non-terminal operations, in-flight outbox deliveries, or unresolved execution leases.
2. **Inventory:** capture all user-linked run IDs, approval IDs, operation IDs, and execution-idempotency keys before changing any attribution.
3. **Terminalize/block:** wait for approvals and operations to reach terminal states; do not silently cancel unknown external side effects.
4. **Erase execution content:** delete approval snapshots; redact run-step snapshots, operation payload/result, outbox payload, and idempotency responses; verify each resource.
5. **Anonymize identity:** null approval requester/approver and operation actor direct IDs; null audit actor IDs; remove the user-to-subject mapping.
6. **Existing account cleanup:** remove personal profile/settings/conversations and membership only after tenant ownership, organization conversation, and storage handoff preconditions pass.
7. **Auth finalization:** invoke Auth Admin deletion only after every resource verifies and no restrictive FK remains.
8. **Recovery:** preserve the existing two-phase finalization marker and lease fencing.

Every mutation must be idempotent, tenant-scoped, bounded by the captured inventory, and verified before the next dependent step.

## 6. Mandatory implementation gates

Implementation is blocked until all of these are available:

1. Recover the seven missing baseline SQL source files byte-for-byte from a trusted source. In particular, recover the original `approval_requests` table definition and all identity FKs/check constraints.
2. Inspect all current API, AgentCore, approval, operation, status-read, outbox, and audit call sites for assumptions that actor IDs are always non-null.
3. Add disposable PostgreSQL 17 tests for:
   - requester and approver anonymization while preserving approval history;
   - pending approval blocks deletion;
   - no self-approval bypass after anonymization;
   - operation idempotency replay before and after direct-ID anonymization;
   - actor subject-key isolation across organizations and users;
   - in-flight/unknown-outcome operation and outbox blockers;
   - sensitive payload redaction and verification;
   - no remaining FK to the deleting Auth user before finalization;
   - lease loss and process crash at each dependency boundary.
4. Add Python tests proving dependency ordering and fail-closed behavior.
5. Run automatic CI and verify all checks against the exact source commit.

## 7. Explicit non-goals and safety boundaries

- No cascade deletion of tenant-owned approvals or operation history.
- No deletion of organization data merely because a member leaves.
- No unverified mutation of the missing `approval_requests` schema.
- No direct LLM/model control of deletion, actor identity, subject keys, or retention policy.
- No activation of the account-deletion worker.
- No canonical Supabase query or mutation, migration, production deployment, or secret change.

## 8. Outcome

- Identity-retention policy: **designed**.
- Pseudonymous actor-key strategy: **designed; not implemented**.
- Sensitive execution-data coverage: **policy and dependency sequence designed; implementation pending**.
- Approval requester/approver schema: **implementation blocked pending exact baseline source**.
- Account-deletion worker: **remains disabled**.
- Production and canonical Supabase: **unchanged**.

Next phase: recover the authoritative baseline SQL sources and build a complete FK/call-site dependency map before writing the remediation migration.
