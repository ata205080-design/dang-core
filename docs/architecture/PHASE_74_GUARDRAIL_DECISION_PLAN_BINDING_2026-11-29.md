# Phase 74 — Guardrail Decision / Plan Binding

Date: 2026-11-29

## Finding

`AgentCore.handle()` awaited the guardrail decision and then proceeded to dispatch the plan, but did not verify that the returned decision referred to the exact plan just produced by the planner. It also did not verify that the guarded step list had the same ordered step identities and tool identities as the plan, or that the top-level decision status agreed with its per-step approval flags.

The production `GuardrailEngine` currently constructs a matching decision. However, the Agent Core boundary did not enforce that contract. A stale, miswired, or defective guardrail implementation could return an unrelated `allowed` decision and the caller would still dispatch the current plan.

## Change

- `apps/api/src/dang/core/agent.py` now fails closed with `GuardrailDenied` unless:
  - decision.plan_id exactly matches plan.plan_id;
  - decision covers exactly the same number of steps;
  - each ordered guarded step matches the planned step ID and tool ID;
  - the decision status is `approval_required` iff at least one guarded step requires approval, otherwise `allowed`.
- `tests/test_agent_core.py` adds regression coverage for a decision bound to a different plan and for a guarded step identity mismatch. Both assert that no tool dispatch occurs.
- `.github/workflows/ci.yml` now includes `apps/api/src/dang/core/agent.py` in the Ruff check and `tests/test_agent_core.py` in the changed test lint scope.

This is an in-process contract validation only. It does not replace the live policy checks in GuardrailEngine or the approval enforcement in ToolDispatcher.

## Verification

- All modified source, test, and workflow files were fetched before update, written only on `integration/dang-backend-safe-consolidation-2026-11-29`, and fetched back; exact content matched.
- No local pytest/Ruff execution is claimed.
- GitHub Actions runner allocation has been failing before step execution (`runner_id=0`, empty runner name, no steps) in recent runs. Runtime verification remains pending.

## Safety boundary

No Supabase schema/data or migration changed. No n8n workflow was activated or modified. No Cloudflare, Neon, payment, secrets, production deployment, PR merge, or default-branch change was made.

## Gate

Source-level fail-closed check and regression tests are recorded. Runtime verification is pending; this phase is not frozen.
