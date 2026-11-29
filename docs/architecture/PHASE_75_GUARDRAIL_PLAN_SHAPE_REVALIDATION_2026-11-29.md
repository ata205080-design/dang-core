# Phase 75 — Guardrail Plan Shape Revalidation

Date: 2026-11-29

## Findings

The Planner already enforces that a response-only step is unique and final, and that binding targets are unique. GuardrailEngine independently rechecks plan dependencies, tool authorization, schemas and bindings, but did not independently repeat those two structural invariants.

Because GuardrailEngine is the last plan-level policy boundary before AgentCore dispatch, relying exclusively on planner validation left an avoidable trust gap if a malformed or alternate Planner implementation supplied an ExecutionPlan.

## Changes

- `apps/api/src/dang/guardrails/engine.py` now rejects more than one response step and any response step that is not final.
- GuardrailEngine now rejects duplicate binding target pointers within a tool step.
- GuardrailEngine validates the syntax of every binding source JSON Pointer before execution.
- `tests/test_guardrails.py` adds regression cases for a response step before a tool step, duplicate binding targets, and malformed source JSON Pointers.
- `.github/workflows/ci.yml` includes the guardrail engine in Ruff checks and `tests/test_guardrails.py` in the changed test lint scope.

## Verification

- All modified source, test and workflow files were fetched before update, written only on `integration/dang-backend-safe-consolidation-2026-11-29`, and fetched back; exact content matched.
- No local pytest/Ruff execution is claimed.
- Recent GitHub Actions runs fail before runner allocation (`runner_id=0`, empty runner name, no steps). The tests remain unexecuted.

## Safety boundary

No Supabase schema/data or migration changed. No n8n workflow was activated or modified. No Cloudflare, Neon, payment, secrets, production deployment, PR merge, or default-branch change was made.

## Gate

Source-level guardrail hardening and regression-test source are recorded. Runtime verification remains pending; this phase is not frozen.

## CI result

The workflow runs triggered by the Phase 75 commits (`46270848576`, `46270848587`) completed as failures before any job step started. A subsequent regression test was added in commit `c49aae268accff14f2423b59c1110206e20036c7`; its execution is also pending. The job records report `runner_id=0`, empty runner names and empty step arrays. This confirms no CI test or lint step ran; it does not identify the underlying GitHub runner-allocation cause.
