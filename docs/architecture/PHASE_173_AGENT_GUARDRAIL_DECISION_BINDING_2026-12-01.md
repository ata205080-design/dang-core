# Phase 173 — Bind guardrail decisions to the exact AgentCore plan

Date: 2026-12-01
Branch: `feature/backend-architecture-alignment`

## Finding

AgentCore awaited GuardrailEngine but did not independently verify that the
returned decision belonged to the exact plan it was about to execute. The
production GuardrailEngine currently emits a matching decision, but the
AgentCore boundary also needs to fail closed against stale, miswired, or
defective guardrail implementations.

## Change

Before any tool dispatch, AgentCore now verifies:

1. The guardrail decision's plan ID equals the planner's plan ID.
2. The decision covers every planned step exactly once and in the same order.
3. Each guarded step ID and tool ID matches its corresponding planned step.
4. The top-level decision status agrees with the per-step approval flags.

Any mismatch raises `GuardrailDenied`; no tool dispatch is reached.

A parameterized regression test covers a mismatched plan ID, step ID, tool ID,
and both directions of approval-status inconsistency. It asserts that the
dispatcher receives no calls.

## Validation

- GitHub read-back confirms the source and regression test are present.
- The regression test has five parameterized negative cases.
- No successful CI run is currently available for the latest commit; no pytest
  or Ruff execution is claimed.
- The prior automatic Python Quality and Squid jobs for the preceding identity
  fix failed before reporting steps (`steps: null`). No manual retry was run.

## Safety

No database or migration was changed. No production service, egress provider,
or external integration was activated. Durable Run remains disconnected from
AgentCore pending canonical migration recovery and verified PostgreSQL 17,
Python, Ruff, and end-to-end lifecycle tests. PR #7 remains Draft and unmerged.
