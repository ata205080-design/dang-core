# Phase 132 — Ambiguous Executor Outcome Handling

Date: 2026-11-30
Branch: `feature/operation-ledger-outbox`

## Objective

Prevent the shared tool dispatcher from converting an uncertain provider execution into a terminal failure. This applies to the existing external integration provider adapter and future provider adapters without replacing or disabling external integration provider.

## Source changes

- `apps/api/src/dang/tools/dispatcher.py`
  - Exceptions raised during executor invocation or response validation now produce `ExecutionStatus.ACCEPTED`.
  - The response carries `EXECUTOR_OUTCOME_UNKNOWN` and explicitly instructs callers not to retry until reconciliation.
  - The dispatcher does not call terminal `complete_idempotency` for this accepted outcome.
  - Removed the now-unused `httpx` import.
- `tests/test_tool_dispatcher.py`
  - Added a simulated `httpx.ReadTimeout` test.
  - Verifies that the in-memory idempotency store replays the accepted/unknown response without invoking the executor a second time.
  - Updated invalid executor-output expectations to remain non-terminal because the provider may already have performed side effects.

## Compatibility and scope

- Existing external integration provider webhook URL, shared-secret header, HTTPS requirement, redirect policy, request payload and response contract were not changed.
- No external integration provider workflows were edited, activated, published or disabled.
- No provider routing, registry, approval policy, role policy, billing, RAG, or mobile-client code was changed.
- Changes are additive at the shared dispatcher boundary.

## Important limitation — durable idempotency

The in-memory test proves only process-local replay behavior. In the durable path, the dispatcher leaves the idempotency reservation non-terminal and does not complete it as failed. Whether an expired reservation can later be reclaimed depends on the canonical SQL implementation of `reserve_execution_idempotency` and its lease rules.

The canonical historical migration sources required to verify that RPC are not currently available in the repository. Therefore this phase does **not** claim that cross-process or post-lease automatic replay is fully prevented. A durable unknown-outcome/quarantine transition and reconciliation path must be verified against the exact canonical SQL before production use. Do not invent or apply a replacement migration.

The separate transactional operation-outbox path was also read-checked: `SupabaseToolOperationHandler` maps a dispatcher `ACCEPTED` result to `unknown_outcome`, and `OperationOutboxWorker` treats that status as terminal, quarantines the outbox event, and does not blindly retry it. This is the safer durable execution route already present in the branch. The remaining lease-expiry caveat above applies to direct synchronous dispatch using the execution-idempotency RPC, outside that operation-outbox lifecycle.

## Validation status

- GitHub read-back confirmed the changed dispatcher and test files contain the intended edits.
- The branch head was checked after each sequential write.
- Unit tests, Ruff, full CI, and disposable PostgreSQL integration tests have **not** been run successfully for this phase. No test-pass claim is made.
- `main` remains at `955e6f916d097c248818126c214b44b21b16d5a9`.
- PR #4 remains open and unmerged.

## Operational safety

No Supabase migration or database mutation was performed. No external integration provider activation, workflow mutation, scheduler/worker activation, secret change, Cloudflare deployment, merge, or production deployment was performed.
