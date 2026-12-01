# Phase 187 — Approval persistence state-collapse audit

Date: 2026-12-01
Branch: `feature/backend-architecture-alignment`
PR: #7 (Draft)

## Scope

Read-only source audit of:
- `apps/api/src/dang/tools/approvals.py`
- `apps/api/src/dang/tools/supabase_execution_persistence.py`
- `apps/api/src/dang/tools/dispatcher.py`
- `tests/test_tool_dispatcher_durable.py`

No runtime code, migration, or database object was changed.

## Finding: persistence adapter collapses approval lifecycle states into approved-or-absent

The Python `ApprovalRecord` exposes only a boolean `approved`. It has no authoritative status field capable of representing pending, rejected, expired, or revoked states.

The Supabase adapter's `get_approval` query explicitly filters `approval_requests.status = approved`. Every other state, as well as a missing record, is returned to the dispatcher as `None`. The dispatcher then passes that value to `validate_approval`, which returns only a boolean.

Consequently, the execution path cannot distinguish:
- a still-pending approval that should remain pending;
- an explicitly rejected approval;
- an expired approval;
- a missing or cross-tenant approval reference;
- a malformed or otherwise invalid approval record.

The approval decision RPC does expose outcomes `approved`, `rejected`, and `expired`, but that richer lifecycle information is not represented by the record-read contract used during execution.

## Consequences

- Pending and rejected approvals can be treated alike as simply invalid/absent.
- The dispatcher cannot return a reliable lifecycle-specific response based on the persisted state.
- A retry may appear to need a new approval even when an existing approval is pending or terminal.
- Audit and operational diagnostics lose the distinction between user rejection, expiry, and lookup failure.

This is a lifecycle correctness and observability defect. The inspected execution path fails closed when approval validation returns false; this audit does not establish an approval bypass.

## Required correction

1. Define one authoritative approval-state enum aligned with persisted database states and decision RPC outcomes.
2. Read the approval by tenant and approval ID without filtering away non-approved states; preserve strict tenant scoping and minimal field selection.
3. Parse and validate the returned state explicitly. Unknown states and malformed identity fields must fail closed.
4. Distinguish pending, approved, rejected, expired, revoked (if supported), and not-found outcomes in the domain contract.
5. Keep authorization separate from state parsing: only an approved, unexpired record bound to the same tenant, requester, approver, stable operation identity, payload fingerprint, tool/version, and immutable execution snapshot may authorize execution.
6. Preserve original request ID and trace metadata for audit, while using stable operation identity for retries as documented in Phase 186.
7. Keep the approval ID in pending responses and never silently create a replacement approval when a supplied ID refers to a non-approved or invalid record.
8. Implement the persistence contract and SQL changes only after the authoritative baseline migration sources are recovered and the schema contract is verified.

## Regression coverage required

- Pending record remains pending and does not invoke an executor or create an executable outbox operation.
- Rejected and expired records return distinct fail-closed outcomes.
- Approved, unexpired record with matching stable operation identity and exact execution snapshot is accepted.
- Cross-tenant, wrong requester, self-approval, wrong tool/version, changed arguments, changed idempotency key, and expired references are rejected.
- Unknown persisted status and malformed approval rows fail closed.
- Same logical operation retried under a new transport request ID preserves approval validity while retaining the original request ID in audit metadata.
- Both synchronous dispatch and durable acceptance follow the same state contract.

## Release boundaries

- Source-level audit only; no Python, Ruff, PostgreSQL, or SQL tests were executed.
- Seven authoritative historical baseline migration sources remain unavailable; do not reconstruct them from schema snapshots.
- No production database write/migration, deployment, provider activation, AgentCore durable wiring, or PR merge was performed.

## Exit status

**Phase 187 identified an approval lifecycle state-collapse in the persistence read contract.** Runtime correction is deferred until the authoritative schema and baseline migration sources are available, and the stable approval identity contract from Phase 186 is implemented with regression coverage.
