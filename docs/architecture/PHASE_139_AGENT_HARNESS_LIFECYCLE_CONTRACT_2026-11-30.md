# Phase 139 — Agent Harness Lifecycle Contract

Date: 2026-11-30
Branch: `feature/operation-ledger-outbox`

## Objective

Introduce a provider-neutral, versioned lifecycle contract for Agent runs without replacing or changing the existing AgentCore, Planner, Guardrails, ToolDispatcher, operation outbox, or external integration provider runtime.

## Implemented

Added `apps/api/src/dang/core/harness.py`:

- Explicit run states: created, planning, running, waiting_for_approval, waiting_for_user, paused, completed, failed, rejected, cancelled, and unknown_outcome.
- A closed transition graph; terminal states cannot be resumed.
- Tenant/actor/request-bound run snapshots with optimistic version numbers.
- Separate checkpoint revision numbers and current step identifiers.
- Immutable policy ceilings for wall time, steps, tool calls, model calls, tokens, and estimated cost. Enforcement belongs to the next Loop Controller phase.
- Immutable counters for the same run-level accounting dimensions.
- JSON-only checkpoint validation, finite-number enforcement, deep-copy isolation, and a 64 KiB checkpoint limit.
- Optimistic concurrency checks for state transitions and checkpoint updates.
- Unknown external outcomes require an explicit error code and remain terminal, consistent with the existing operation-outbox quarantine rule.

Added `tests/test_harness.py` with eight focused tests covering lifecycle transitions, stale versions, terminal-state fencing, unknown-outcome handling, checkpoint versioning, state restrictions, invalid/oversized checkpoint payloads, and safe user-wait resumption.

## Compatibility and boundaries

- Existing `AgentCore.handle()` and its current synchronous multi-step behavior are unchanged.
- Existing single-tool durable acceptance and operation-outbox worker are unchanged.
- No external integration provider adapter, workflow, credential, or execution contract was changed.
- This phase provides in-memory typed contracts and pure transition/checkpoint functions only. It does not claim durable database persistence or production resume endpoints.
- The next phases will add loop enforcement and the persistence/approval integration only after their contracts are reviewed.

## Validation status

- New source and test files were read back from the target branch.
- Eight tests are authored but have not been executed in this environment.
- No passing CI or Ruff result is claimed.

## Non-actions

- No Supabase migration, schema, RLS, RPC, row, or storage mutation.
- No canonical migration was reconstructed or applied.
- No external integration provider workflow or credential was changed or activated.
- No worker or scheduler was enabled.
- No PR merge, deployment, or production release.
- `main` was not modified.
