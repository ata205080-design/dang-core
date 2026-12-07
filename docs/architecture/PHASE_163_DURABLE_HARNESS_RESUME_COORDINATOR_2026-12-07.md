# Phase 163 — Durable Harness Resume Envelope Coordinator

Date: 2026-12-07
Branch: `feat/agent-harness-completion`
Base: `feature/operation-ledger-outbox`
Status: **IMPLEMENTED AS A RESUME ADAPTER — CI verification pending; not wired into AgentCore**

## Purpose

Connect the existing versioned AgentResumeEnvelope contract to the append-only Harness checkpoint store. The coordinator must persist only bounded, secret-filtered plan state and successful completed-step results, then restore only against the current tenant/actor/request and currently authorized tool catalog.

## Implementation

`apps/api/src/dang/core/durable_resume.py` adds `DurableHarnessResumeCoordinator`.

### Save path

- Uses `encode_resume_envelope` to serialize the validated plan and successful completed results.
- Binds the envelope to organization, actor, and request IDs.
- Reuses the existing sensitive-field denylist, output-schema validation, step-order validation, and 40 KiB envelope bound.
- Stores the envelope inside a versioned Harness checkpoint via `save_checkpoint` and `SupabaseHarnessCheckpointStore.save`.
- Requires the current lease token; a rejected checkpoint write fails closed.

### Restore path

- Loads the latest checkpoint by durable run ID (distinct from request ID).
- Rechecks organization, actor, request, and run identity.
- Revalidates the resume envelope against the current tool catalog, role, tool version, enabled state, tenant scope, schemas, dependencies, and completed-result ordering.
- Returns the restored snapshot, execution plan, and successful results only after every check passes.

## Tests

`tests/test_durable_resume.py` covers round-trip restoration with distinct run/request IDs, current-tool version drift, actor mismatch, secret-bearing plan rejection before persistence, and absent-checkpoint behavior.

## Explicit non-integration boundary

This coordinator is not yet invoked by AgentCore. It does not decide when to resume, reacquire leases, verify ambiguous external side effects, or reconcile in-flight provider executions. The recovery handler must classify every unresolved tool intent before the plan can advance; no blind replay is permitted.

No live Supabase migration, deployment, worker activation, scheduler activation, secret change, or PR merge is performed.
