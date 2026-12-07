# Phase 167 — AgentCore Durable Harness Dependency Boundary

Date: 2026-12-07
Branch: `feat/agent-harness-completion`
Base: `feature/operation-ledger-outbox`
Status: **IMPLEMENTED AND VERIFIED IN CI AS OPTIONAL DEPENDENCY INJECTION — execution path unchanged**

## Purpose

Prepare the existing AgentCore constructor to receive the completed durable run, recovery, step-journal, and resume components without changing the existing request path. This keeps the current in-memory lifecycle intact while the durable execution path is integrated behind an explicit gate.

## Changes

- AgentCore accepts four optional dependencies: `DurableHarnessRecoveryHandler`, `DurableRunCoordinator`, `DurableStepJournal`, and `DurableHarnessResumeCoordinator`.
- All four must be injected together; partial wiring fails at construction.
- A read-only `durable_harness_configured` property exposes whether the complete component set is present.
- The existing `handle` method and default runtime construction remain unchanged in this phase.
- No environment flag enables durable execution yet; this phase cannot accidentally switch production requests onto a partial durable path.

## Tests

`tests/test_agent_core.py` verifies complete optional dependency injection and rejection of partial injection. Existing AgentCore behavior tests remain unchanged.

## Verification

Successful GitHub Actions runs for feature-branch commit `d77a2a45d2b0e3a2411ba404bb6e23eabe14a46b`:
- Python Quality `47780939676`: full Python suite, lint, migration SQL chain, and baseline replay passed.
- Squid Egress Proxy Runtime `47780948940`: completed successfully.

## Explicit non-integration boundary

This phase does not call the durable components from `AgentCore.handle`, does not change runtime factory wiring, and does not enable durable execution. The next phase must add the actual admission/dispatch/checkpoint/finalization hooks and end-to-end crash-boundary tests before a runtime flag is introduced.

No live Supabase migration, deployment, worker activation, scheduler activation, secret change, or PR merge is performed.
