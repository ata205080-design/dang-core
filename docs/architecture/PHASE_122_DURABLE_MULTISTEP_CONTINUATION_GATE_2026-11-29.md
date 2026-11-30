# Phase 122 — Durable Multi-Step Continuation Gate

Date: 2026-11-29
Branch: `feature/operation-ledger-outbox`
Status: Read-only architecture audit; implementation intentionally blocked

## Verified existing primitives

- `SupabaseExecutionPersistence` can claim, renew, and release a run lease.
- It can record a run step using a run ID and lease token.
- It can retrieve a contiguous run-step resume state.
- The database trigger requires an active run lease for run-step transitions.
- The operation outbox worker executes a single accepted `tool.execute.v1` operation and records the operation outcome under a fenced operation lease.

## Missing integration contract

The current AgentCore flow still generates an `ExecutionPlan` in memory for each request. The inspected runtime does not:

1. Create a durable `agent_runs` record before the plan begins.
2. Persist an immutable plan snapshot, ordered step definitions, dependencies, and binding metadata.
3. Persist a stable mapping from AgentCore plan steps to operation IDs before dispatch.
4. Reconcile a completed operation result into the matching run step.
5. Resume the next dependent step under a run lease after an operation succeeds.
6. Pause and resume the run around approval state changes.
7. Provide a complete run result contract for the mobile client after all steps finish.

The existing `record_agent_run_step` RPC requires an existing `agent_runs` row and a current run lease. The inspected execution persistence adapter has no run-creation method. The existing recovery primitives therefore cannot be treated as a complete durable planner/continuation engine.

## Canonical schema blocker

The baseline manifest lists seven applied historical migrations whose exact SQL source files are absent from the repository:

- `20261116100312_dang_initial_private_schema.sql`
- `20261116100324_dang_security_and_fk_index_hardening.sql`
- `20261116185828_dang_auto_create_profile_on_signup.sql`
- `20261126150525_dang_multitenant_core_v1.sql`
- `20261126150631_dang_rls_hardening_and_fk_delete_scope.sql`
- `20261126150925_dang_rls_tenant_scoping_and_rag_v1.sql`
- `20261126151030_dang_rls_policy_performance_and_fk_indexes.sql`

At least one of these missing sources defines the canonical `agent_runs` schema and tenant constraints. Its exact source must be recovered from a trusted repository, developer clone, release artifact, or backup. Do not infer its columns, constraints, triggers, or RPC behavior from the current live database.

A recovery search was also performed across all 12 branches currently visible in `ata205080-design/dang-core` and through the connected GitHub code search for each exact migration filename. None of the seven files was found in those accessible sources.

## Safe decision

- Keep asynchronous operation acceptance limited to one independent tool step.
- Keep dependent/multi-step plans on the existing synchronous execution path.
- Do not create a speculative `agent_runs` migration or a replacement table.
- Do not enable the operation worker in production.
- Do not apply any migration until the seven exact baseline sources are recovered and the migration baseline gate is clean.

## Next implementation prerequisites

1. Recover and verify the exact seven canonical migration files.
2. Inspect the authoritative `agent_runs` schema and existing status/creation RPCs.
3. Design a tenant-scoped run creation contract that atomically stores the immutable plan snapshot.
4. Implement operation-to-run-step reconciliation with run-lease fencing.
5. Implement continuation that advances only after contiguous verified successful steps.
6. Add approval pause/resume and unknown-outcome handling.
7. Add authenticated run status/result retrieval and mobile API tests.
8. Execute local tests and staging database verification before any production activation.

## Verification status

This phase made no application source, migration, or database changes. It records a blocking audit finding only. Tests were not executed. No merge or deployment was performed.
