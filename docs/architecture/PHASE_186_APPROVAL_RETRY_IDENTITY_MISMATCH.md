# Phase 186 — Approval identity versus retry request-ID audit

Date: 2026-12-01
Branch: `feature/backend-architecture-alignment`
PR: #7 (Draft)

## Scope

Read-only review of the approval and idempotency identity contracts in:
- `apps/api/src/dang/tools/dispatcher.py`
- `apps/api/src/dang/tools/approvals.py`
- `apps/api/src/dang/tools/operation_ledger.py`
- `tests/test_tool_dispatcher_durable.py`

No runtime code, migration, or database object was changed.

## Finding: approval is bound to a transient request ID while operation retries deliberately are not

The durable `accept_operation` path constructs an operation fingerprint after explicitly removing `request_id` and `trace_id` from the fingerprint payload. Its comment states that these are observability identifiers and that a retry with a fresh request/trace ID must retain the same operation fingerprint.

However, when an approval is first created, the dispatcher persists `request_id=context.request_id`. On a subsequent call with the same approval ID and same logical operation but a new request ID, it calls `validate_approval` with `request_id=context.request_id` from the new HTTP request. `validate_approval` requires exact equality with the request ID stored in the approval record.

Therefore, the same logical operation can have a stable idempotency fingerprint while its previously issued approval fails validation solely because the transport-level request ID changed.

The synchronous `dispatch` path has the same request-ID equality requirement when validating an existing approval.

## Consequences

- A client retry after a timeout, reconnect, app restart, or gateway retry may be unable to use the approval it already received if the retry gets a new request ID.
- The durable path may return `AWAITING_APPROVAL` again instead of accepting the approved operation.
- The returned approval ID may also be dropped on that path, as documented in Phase 185.
- This is a liveness/correctness defect, not evidence that an unapproved operation can execute. The current validation fails closed.

## Required correction

Separate the durable operation identity from the per-attempt request/trace identity.

1. Keep the original request ID on the approval record for audit and correlation.
2. On retry, identify the same logical operation using tenant, authenticated actor, tool/provider/version, canonical arguments, and the original idempotency key (or a durable operation fingerprint that includes these values).
3. Validate the approval against that stable operation identity and its immutable execution snapshot, not against the retry's new transport request ID.
4. Preserve the approval ID in all pending responses.
5. Reject missing, expired, cross-tenant, cross-actor, mismatched-snapshot, and mismatched-idempotency-key references without creating a replacement approval.
6. Apply the same contract to both `accept_operation` and `dispatch`.
7. Keep request ID and trace ID in audit metadata, but do not make them the sole identity for resuming the same logical approved operation.

Do not simply remove the request-ID check without adding stable tenant/actor/payload/idempotency binding. Do not infer pending versus rejected from the existing boolean `approved`; the persistence contract still needs an authoritative approval state.

## Regression tests required

For both durable acceptance and synchronous dispatch:
- Create approval under request ID A.
- Retry the same logical operation under request ID B, with same tenant, actor, tool/version, arguments, approval ID, and idempotency key.
- Verify that the approval is accepted only when its immutable snapshot matches and the stable operation identity is unchanged.
- Verify that changing tenant, actor, tool/version, arguments, or idempotency key is rejected.
- Verify that no executor/outbox operation is created for pending or invalid approval.
- Verify that the approval ID is retained in pending responses.

These tests must use the actual dispatcher path and assert ledger/executor side effects, not only call `validate_approval` directly.

## Release boundaries

- Source-level audit only; no Python, Ruff, PostgreSQL, or SQL tests were executed.
- Seven authoritative historical baseline migration sources remain unavailable; do not reconstruct them.
- No production database write/migration, deployment, provider activation, AgentCore durable wiring, or PR merge was performed.

## Exit status

**Phase 186 identified a deterministic mismatch between stable retry identity and approval request-ID binding.** Implementation is deferred until the approval persistence/state contract is corrected with regression coverage.