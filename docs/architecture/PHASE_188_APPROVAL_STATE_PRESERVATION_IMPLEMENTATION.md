# Phase 188 — Approval lifecycle state preservation

Date: 2026-12-01
Branch: `feature/backend-architecture-alignment`
PR: #7 (Draft; base unchanged)

## Scope

Implement the narrow Python-side correction identified by Phase 187 without changing database schema or weakening the approval gate.

## Changes

1. Added an explicit `ApprovalStatus` enum for the persisted states `pending`, `approved`, `rejected`, and `expired`.
2. Made `ApprovalRecord.approver_id` optional so a pending row with no approver can be represented accurately. Kept the existing `approved` field for compatibility and require it to agree with the explicit state.
3. Changed the tenant-scoped approval lookup to read the row by organization and approval ID without filtering out non-approved states. Unknown states and malformed identities fail closed.
4. Updated both synchronous dispatch and durable operation acceptance:
   - A matching, unexpired pending approval returns `AWAITING_APPROVAL` with the same approval ID.
   - Rejected, expired, missing, or identity-mismatched approval references return `REJECTED`.
   - Only an approved, unexpired, correctly bound approval proceeds to the existing immutable execution-snapshot comparison.
   - Pending or invalid approvals do not invoke the executor or create an executable operation.
5. Added regression tests for lifecycle-state reads, pending-ID preservation in both dispatcher paths, and fail-closed handling of rejected/expired approvals. Updated the legacy invalid-reference assertion to expect rejection.

## Verification

For head `58380c8f7d5917a92560dc0986394215acb0f6f9`:

- Python Quality — Push #46624003733: passed; `1083 passed, 2 warnings`; Ruff passed.
- Python Quality — PR #46624013712: passed.
- Durable Run PostgreSQL Contract — PR #46624013393: passed.
- Squid Egress Proxy Runtime — Push #46624003892: passed.
- Squid Egress Proxy Runtime — PR #46624013405: passed.
- Google Play RTDN Ordering SQL — Push #46624003838: passed.

The first test attempt exposed two test issues (PostgREST mock rows were returned as an object rather than a row array; a legacy test expected an invalid approval reference to remain awaiting approval). Both were corrected, and the final Python Quality runs passed.

## Explicitly unresolved

- Phase 186 stable approval identity across a new transport `request_id` remains unresolved. The request-ID check has not been removed. Do not remove it until the approved immutable snapshot and original idempotency key are proven to bind the same tenant/actor/tool/arguments operation on both dispatcher paths.
- AgentCore still does not persist the pending plan, exact pending step, approval ID, and original idempotency identity through the durable Harness checkpoint. Generic resume of `WAITING_FOR_APPROVAL` remains blocked.
- The seven authoritative historical baseline migration sources remain missing. No SQL migration was added or applied, and no production database was touched.

## Exit status

**Phase 188 Python lifecycle-state preservation is implemented and CI-verified.** This does not complete approval resume, does not authorize AgentCore-to-Durable-Run wiring, and does not clear the release blockers above. No deployment, production migration, or PR merge was performed.
