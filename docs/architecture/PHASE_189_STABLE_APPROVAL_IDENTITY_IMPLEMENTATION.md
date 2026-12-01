# Phase 189 — Stable approval identity across transport retries

Date: 2026-12-01
Branch: `feature/backend-architecture-alignment`
PR: #7 (Draft; unmerged)

## Problem

The operation fingerprint excludes per-attempt request and trace IDs so a retry can use a fresh transport request ID. Approval validation, however, was tied to the current request ID. Simply removing that comparison would weaken the approval boundary.

## Implementation

1. Added the original request ID, organization ID, actor ID, and original idempotency key to each newly created immutable approval execution snapshot.
2. Added a service-role-only adapter read for the approval snapshot. The lookup is scoped by both organization ID and approval ID and is used for pending and decided approvals.
3. Included the idempotency key in the approval payload fingerprint. A different idempotency key therefore creates a different approval binding rather than reusing a pending approval row and replacing its snapshot.
4. Before a pending approval can be returned or an approved action can proceed, the dispatcher compares the exact persisted snapshot against:
   - the approval row's original request ID;
   - the current tenant and actor;
   - tool ID and version;
   - exact arguments;
   - original idempotency key.
5. The same binding is enforced in both `accept_operation` and synchronous `dispatch`.
6. After the snapshot proves the original request identity, approval validation remains bound to that original request ID. The response and operation metadata continue to use the current transport request ID.
7. Added regression coverage for pending and approved retries with fresh request IDs, changed idempotency keys, snapshot mismatches, and tenant-scoped snapshot retrieval.

No request-ID validation was removed as a bypass. No SQL schema migration was introduced.

## Verification on head `8cec4366b424e3eb5e292b20719f022c2d8fd84e`

- Python Quality — PR run #46627165936: **passed**.
- Python Quality — push run #46627156353: **passed**.
- Pytest: **1,086 passed, 2 warnings**.
- Ruff: **all checks passed**.
- Durable Run PostgreSQL Contract — PR run #46627165951: **passed**.
- Squid Egress Proxy Runtime — PR run #46627165905: **passed**.
- Squid Egress Proxy Runtime — push run #46627156358: **passed**.
- Google Play RTDN Ordering SQL — push run #46627156569: **passed**.

The earlier Phase 189 test attempt had five failures caused by test fixtures that lacked the new snapshot contract and one test that did not activate the approval-required path. Those fixtures and the test setup were corrected; the final PR Python Quality run passed.

## Compatibility and security behavior

- Older approval snapshots that do not contain the new identity fields fail closed with a snapshot mismatch. They are not silently upgraded or accepted.
- A different tenant, actor, tool, version, argument set, or idempotency key cannot reuse the approval.
- Pending approvals remain pending and retain their approval ID; no tool execution or operation acceptance occurs while approval is pending.
- Approved snapshots are still retrieved through the existing approved-only RPC before execution/acceptance.

## Remaining blockers

- This phase resolves stable approval identity across transport retries; it does **not** complete durable AgentCore approval resume.
- AgentCore still needs to checkpoint and restore the pending plan, exact pending step, approval ID, approved snapshot binding, original idempotency key, and fresh fencing identity before approval resume can be enabled.
- Generic Durable Run resume must continue to reject `WAITING_FOR_APPROVAL`.
- Seven authoritative historical baseline migration SQL sources remain missing. The release/deployment baseline gate remains blocked.
- AgentCore is not wired to Durable Run. No production migration, deployment, merge, or external integration activation occurred.

## Exit status

**Phase 189 stable approval identity is implemented and CI-verified.** Approval-specific durable resume and the historical baseline-source release gate remain open.
