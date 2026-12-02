# Phase 185 — Pending approval retry identity audit

Date: 2026-12-01
Branch: `feature/backend-architecture-alignment`
PR: #7 (Draft; base unchanged)

## Scope

Read-only source review of the approval retry behavior in:
- `apps/api/src/dang/tools/dispatcher.py` — `accept_operation` and `dispatch`
- `apps/api/src/dang/tools/approvals.py`
- `apps/api/src/dang/tools/contracts.py`
- `tests/test_tool_dispatcher_durable.py`
- `apps/api/src/dang/core/agent.py`

No runtime code or database schema was changed in this phase.

## Finding: an existing pending approval ID is dropped on retry

Both dispatcher paths follow the same shape:
1. If `request.approval_id` is supplied, load that approval record.
2. Call `validate_approval(...)`.
3. If validation is false, return `AWAITING_APPROVAL`.
4. The response's `approval_id` is initialized to `None` and populated only when `request.approval_id is None` and a new approval request is created.

For a legitimate, still-pending approval record (`approved=False`), `validate_approval` correctly returns false. But when the caller retries with the existing approval ID, the dispatcher returns `AWAITING_APPROVAL` with `approval_id=None`, discarding the identifier supplied by the caller.

The same branch also conflates other false-validation cases (missing, expired, wrong tenant/requester, changed fingerprint, wrong tool/version) with an ordinary pending approval. These cases should not all be represented as the same resumable wait. The current `ApprovalRecord` contract exposes only a boolean `approved`; it does not distinguish `pending` from `rejected`. Therefore a safe implementation cannot infer rejection from `approved=False` alone. The persistence contract needs an explicit approval state (for example `pending`, `approved`, `rejected`, `expired`) or an authoritative status RPC before that distinction can be implemented.

## Impact

- A retry while approval is still pending loses the correlation ID in the response.
- A caller that relies on the response to continue polling or display the approval request cannot recover the ID from that response.
- Invalid or expired approval references can be reported as `AWAITING_APPROVAL` rather than a distinct fail-closed rejection.
- This is not evidence of approval bypass: the current validation path does not proceed to operation acceptance when validation fails. It is an approval lifecycle/API correctness defect.

## Existing controls observed

- `validate_approval` requires `approved=True`, unexpired timezone-aware expiry, matching organization, request, requester, a different approver, payload fingerprint, tool ID and tool version.
- When approval validates, the dispatcher separately loads the authoritative execution snapshot and compares tool ID, tool version, arguments and original idempotency key before proceeding.
- AgentCore's generic resume path still rejects `WAITING_FOR_APPROVAL`; this finding does not authorize generic resume or AgentCore-to-Durable-Run wiring.

## Required correction and regression tests

Implement an explicit approval-state decision rather than using a single boolean for all outcomes:
1. If no approval ID is supplied, create or retrieve one idempotently and return its ID.
2. If an approval ID resolves to a matching, unexpired pending record, return `AWAITING_APPROVAL` with that same ID.
3. If the ID is missing, expired, or bound to another tenant/request/actor/fingerprint/tool/version, return a stable `REJECTED` result; do not silently create a replacement. Distinguish rejected from pending only after the persistence model exposes an authoritative state beyond the current boolean.
4. If approved, retain the existing exact execution-snapshot and original-idempotency-key checks.
5. Apply identical semantics to `dispatch` and `accept_operation`.

Add tests for both paths covering pending-ID preservation, missing ID, expired approval, wrong tenant/requester, fingerprint drift, explicit rejected state (after the persistence contract is extended), and approved exact-snapshot acceptance. Assert that no operation is enqueued and no executor is called for every invalid or pending case.

## Release boundaries

- This phase is source-level only; no Python, Ruff, PostgreSQL, or SQL test was executed.
- The seven authoritative baseline migration sources remain unavailable; do not infer or reconstruct them.
- No canonical Supabase migration/write, deployment, provider activation, AgentCore durable wiring, or PR merge was performed.

## Exit status

**Phase 185 identified a concrete approval retry identity defect.** Implementation is deferred until the approval state semantics and persistence contract are confirmed and regression coverage is added.