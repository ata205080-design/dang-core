# Phase 210 — Account Deletion Identity Foreign-Key Remediation

Date: 2026-12-01  
Branch: `feature/backend-architecture-alignment`  
Scope: approval requester/approver identity, operation actor identity, deletion manifest, preflight, resource inventory/mutation/verification, and disposable PostgreSQL regression coverage.

## 1. Changes

Migration `20261201120000_dang_account_deletion_identity_redaction.sql`:

- Changes `approval_requests.requester_id` from NOT NULL / ON DELETE RESTRICT to nullable / ON DELETE SET NULL.
- Changes `approval_requests.approver_id` to ON DELETE SET NULL.
- Adds `requester_redacted` and `approver_redacted` markers with consistency checks.
- Adds a trigger that marks identity redaction; a pending approval whose requester is deleted becomes cancelled with a non-sensitive reason. Approved/rejected decisions remain as historical records while the deleted approver identity is redacted.
- Changes `agent_operations.actor_user_id` from NOT NULL / ON DELETE RESTRICT to nullable / ON DELETE SET NULL.
- Adds `actor_redacted` and a consistency check/trigger. Operation history and idempotency scope are retained; only the direct Auth user reference is removed.
- Adds the `approval_operation_identity` resource to the Python deletion manifest and SQL inventory/mutation/verification path.
- Extends preflight to block deletion while the user's run steps are pending/running/awaiting approval, or operations/outbox events remain unsettled.

## 2. Regression coverage

The account-deletion SQL fixture creates a pending approval requested by the deleting user, an approved decision made by the deleting user, and a completed operation attributed to the deleting user.

The SQL assertions verify that:
- pending approvals are cancelled and requester identity redacted;
- approved history is retained and approver identity redacted;
- operation history remains while actor identity is redacted;
- no direct requester/approver/actor reference remains for the target user.

A separate PostgreSQL test verifies that active run steps and unsettled operations/outbox events block deletion. Python Quality applies the new migration and executes both regression tests.

## 3. Safety boundaries

- No production Supabase query or mutation.
- No Auth Admin deletion.
- No Render deployment or worker activation.
- No account deletion worker enabled.
- PR #7 remains open, Draft, and unmerged.
- This phase does **not** close the separate sensitive-payload gap: run-step snapshots, approval execution snapshots, operation/outbox payloads, and idempotency responses remain for Phase 211. The deletion worker must remain disabled until those payloads are explicitly scrubbed/retained under a documented policy and verified.

## 4. Migration inventory

The branch now contains 47 timestamped feature migrations plus seven missing authoritative baseline sources, for 54 source migrations. The seven missing baseline files remain a release blocker; this phase does not reconstruct or invent them.

## 5. Gate

Phase 210 is implemented in source and awaits automatic PostgreSQL 17 / Python Quality CI. It is not marked frozen until the workflow completes successfully.
