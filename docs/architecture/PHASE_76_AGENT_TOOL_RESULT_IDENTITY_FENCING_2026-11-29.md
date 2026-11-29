# Phase 76 — Agent Tool Result Identity Fencing

Date: 2026-11-29

## Findings

The Agent Core accepted a `ToolExecutionResult` from its dispatcher without checking that the result's `request_id` matched the current trusted execution context. It then appended the result and could use its payload as a dependency for later steps or pass it to the final responder.

The Agent Core also accepted `AWAITING_APPROVAL` without requiring an `approval_id`. That produced an approval-pending response which could not be continued through the approval continuation endpoint.

The concrete dispatcher currently populates both fields on valid paths, but Agent Core is the orchestration boundary and must enforce its own result contract.

## Changes

- `apps/api/src/dang/core/agent.py` now fails closed on a tool result whose `request_id` differs from the current trusted request ID. The mismatched result is not appended, exposed to the responder, or used as a dependency for another step.
- Agent Core now fails closed when a dispatcher reports `AWAITING_APPROVAL` without a non-null `approval_id`.
- `tests/test_agent_core.py` adds regression coverage for both invalid result contracts and updates the valid approval fixture to include an approval ID.
- The CI workflow already includes `agent.py` and `tests/test_agent_core.py` in the relevant lint scope.

## Verification

- Phase 76 workflow runs `46271145078`, `46271145056`, and `46271145059` completed before any job step started; job records show `runner_id=0`, empty runner names and empty step arrays. No test or lint command ran.

- Source and test files were fetched before update, written only on `integration/dang-backend-safe-consolidation-2026-11-29`, and fetched back; exact content matched.
- No local pytest/Ruff execution is claimed.
- GitHub Actions runner allocation remains blocked in recent runs (`runner_id=0`, empty runner name, no steps). Runtime verification remains pending.

## Safety boundary

No Supabase schema/data or migration changed. No n8n workflow was activated or modified. No Cloudflare, Neon, payment, secrets, production deployment, PR merge, or default-branch change was made.

## Gate

Source-level result identity fencing and regression tests are recorded. Runtime verification remains pending; this phase is not frozen.
