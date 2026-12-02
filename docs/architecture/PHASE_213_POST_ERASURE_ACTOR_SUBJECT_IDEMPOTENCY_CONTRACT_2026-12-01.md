# Phase 213 — Post-Erasure Actor Subject and Idempotency Contract

Date: 2026-12-01  
Branch: `feature/backend-architecture-alignment`  
Parent audit: `a51f2a4cc760d07629cbdc97f624a3718d05623a`  
Scope: design-only contract for preserving tenant-scoped operation idempotency after direct Auth identity erasure.

## Decision

Use a random, non-reversible, tenant-scoped actor subject identifier for durable operation identity. Do not use a hash of the Auth UUID, email, phone, or any other deterministic/personal identifier. Do not retain a lookup path after account deletion.

The subject key is an opaque random UUID generated server-side. It is an internal pseudonymous identifier, not an authentication credential and never accepted from an API client, model output, tool payload, or webhook.

## Proposed data contract

### 1. Subject mapping

Introduce a server-owned mapping relation conceptually equivalent to:

- `organization_id`
- `user_id` (FK to Auth identity, with deletion behavior explicitly coordinated)
- `actor_subject_id` (random UUID, unique within the organization)
- creation/audit timestamps

Constraints:
- Unique `(organization_id, user_id)`.
- Unique `(organization_id, actor_subject_id)`.
- The organization/user pair must correspond to an active membership when a mapping is created or used.
- Clients have no direct read/write access.
- Only narrowly scoped SECURITY DEFINER RPCs with empty search_path or trusted service-role code may create/read mappings.
- Never accept `actor_subject_id` as caller authority.

Tenant-scoped keys avoid creating a cross-organization correlation identifier. A user belonging to two organizations receives two unrelated subject IDs.

### 2. Durable operation row

Add non-null `actor_subject_id` to `agent_operations` and retain `actor_user_id` only as nullable attribution while the account exists.

The durable idempotency constraint becomes:

`UNIQUE (organization_id, actor_subject_id, operation_type, idempotency_key)`

The old uniqueness constraint involving `actor_user_id` must be replaced only after a complete backfill and collision/duplicate preflight. Existing operation IDs, statuses, results, timestamps, attempts, and audit metadata remain unchanged.

On account erasure:
- Set `actor_user_id = NULL`.
- Retain `actor_subject_id`.
- Do not delete operation history or change its idempotency namespace.
- Remove the user-to-subject mapping only after all deletion preconditions and dependent cleanup are satisfied.

### 3. Acceptance and replay RPC

The public API continues to accept verified user identity from server-side authentication middleware. It must not accept a subject ID from the caller.

Trusted acceptance flow:
1. Validate active organization membership server-side.
2. Resolve or create the tenant-scoped subject ID for the verified user.
3. Compute the request fingerprint using a versioned canonical contract that includes the subject ID rather than the direct Auth UUID.
4. Insert/replay using `(organization_id, actor_subject_id, operation_type, idempotency_key)`.
5. Return the existing operation outcome without exposing the subject ID.

A deleted user cannot authenticate and therefore cannot issue new operations. Existing operation replay is still internally consistent; no deleted identity is re-created to make replay work.

### 4. Fingerprint compatibility

Do not silently change the current fingerprint algorithm.

- Keep version 1 validation and replay behavior for rows created before this migration.
- Introduce a new fingerprint version whose canonical actor component is `actor_subject_id`.
- Backfill only the new subject column; do not rewrite historical fingerprints.
- For an existing operation replay, compare against the stored fingerprint version and the canonical representation that was originally used. A version-aware compatibility function must be tested for both legacy and new rows.
- A same-key/different-request replay must remain a conflict, including after direct user attribution is nulled.

## Required migration sequence (not executable yet)

1. Recover and verify the seven missing baseline SQL sources byte-for-byte.
2. Reconstruct the complete ordered migration graph and validate the actual `agent_operations`, organization membership, grants, RLS, and approval schemas.
3. Add the subject mapping relation and nullable subject column without dropping the existing unique constraint.
4. Backfill one random subject per distinct `(organization_id, actor_user_id)`, preserving all existing rows and scopes.
5. Preflight for null subject IDs, duplicate target scopes, orphaned memberships, and inconsistent fingerprints.
6. Add and validate the new unique constraint.
7. Deploy the server-side resolver and version-aware acceptance RPC in a coordinated compatibility window.
8. Verify replay/conflict behavior for old and new records.
9. Only then drop the old actor-based unique constraint and make `actor_subject_id` NOT NULL.
10. In the account-erasure transaction, redact direct actor attribution and delete the mapping only after all other identity and payload cleanup is verified.

No step in this document authorizes applying SQL to the canonical Supabase project.

## Required regression tests

### Isolation and authorization
- Authenticated clients cannot read, insert, update, or delete subject mappings directly.
- A client cannot supply or override `actor_subject_id`.
- An inactive or cross-tenant member cannot resolve a subject.
- Two organizations receive unrelated subject IDs for the same Auth user.
- Two users in one organization cannot share a subject ID.

### Idempotency
- Same tenant, same actor, same operation type, same key, same payload replays the original operation.
- Same scope and key with a different payload returns conflict.
- A different actor in the same organization can use the same idempotency key without colliding.
- The same actor in a different organization has an independent scope.
- The same-key replay still resolves after `actor_user_id` is nulled and the mapping is removed.
- Existing version-1 operations replay under the legacy fingerprint contract.
- New version-2 operations use the subject-key fingerprint contract.
- Backfill preserves operation count and produces no duplicate target scopes.

### Erasure and concurrency
- Concurrent first-time mapping creation yields exactly one subject per organization/user.
- Concurrent operation acceptance remains idempotent.
- Deletion racing with operation acceptance is serialized or rejected by a clearly tested membership/deletion-state gate.
- No pending approval, unresolved operation lease, or in-flight outbox delivery can be bypassed.
- Unrelated tenants' records are byte-for-byte unchanged.

## Dependencies and explicit non-goals

This design does not resolve the other Phase 212 blockers:
- sensitive snapshots and payload redaction;
- pending approval preflight and approval policy decision;
- exhaustive Durable Run/operation/outbox lease inspection;
- explicit dependency-graph execution order.

These must be included in the unified account-deletion implementation plan before any worker activation.

## Gate

**Phase 213 design is documented; implementation is blocked.**

Blockers:
- Seven missing authoritative baseline migrations remain unrecovered.
- The current Phase 212 migration has P0 idempotency and payload-redaction gaps.
- Preflight and dependency-ordering gaps remain.
- PostgreSQL 17 migration replay and regression tests must pass on a disposable database before any production consideration.

No SQL migration, application code, database, secret, runtime, or deployment was changed in this phase.
