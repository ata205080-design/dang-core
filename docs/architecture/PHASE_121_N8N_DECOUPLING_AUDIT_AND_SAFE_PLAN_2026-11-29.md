# Phase 121 — n8n Decoupling Audit and Safe Implementation Plan

Date: 2026-11-29
Repository: ata205080-design/dang-core
Audited branch: feature/operation-ledger-outbox
Audited branch HEAD before this report: 763aad4e73fde6a0d22f0f6d052aa089cfc9f354

## Executive finding

The current Agent Core runtime is not n8n-independent. n8n is a construction-time dependency, a registry-time dependency, an execution-time dependency, and a recovery-observation dependency. This prevents a clean product installation where core capabilities work without n8n.

This report records source-level findings only. It does not change runtime behavior, database schema, credentials, workflow activation, or deployment.

## Verified coupling points

1. `apps/api/src/dang/core/runtime_factory.py`
   - `build_agent_core_runtime` requires `DANG_N8N_WEBHOOK_URL` and a 32-character `DANG_N8N_SHARED_SECRET`.
   - It unconditionally constructs `N8nAdapter` and injects it as the `ToolDispatcher` executor.
   - Therefore Agent Core cannot currently be constructed without n8n configuration, even when a tenant only needs non-n8n/internal tools.

2. `apps/api/src/dang/tools/contracts.py`
   - `ToolDefinition.workflow_id` is mandatory.
   - The execution contract therefore exposes an n8n/workflow-specific concept as a required field in the generic tool model.

3. `apps/api/src/dang/tools/supabase_registry.py`
   - Tool lookup requires `tool_registry.config.workflow_key`.
   - It then queries `workflow_registry`, requires an enabled row and non-empty `n8n_workflow_id`, and intersects tool/workflow roles.
   - This means tools cannot be discovered unless they are bound to an enabled n8n workflow.

4. `apps/api/src/dang/app.py`
   - The optional recovery runner is also n8n-bound: enabling `DANG_RECOVERY_ENABLED` requires `N8N_API_BASE_URL`, `N8N_API_KEY`, and `DANG_RECOVERY_WEBHOOK_KEY`.
   - It constructs `N8nExecutionObserver`.
   - The operation worker is exposed through protected `/internal/operations/run-batch`; this is a manually/internally triggered batch endpoint, not an autonomous scheduler or lifecycle worker.

5. Tests encode the current coupling:
   - `tests/test_agent_runtime_factory.py` explicitly expects missing n8n configuration to prevent runtime construction and expects `N8nAdapter` to be the dispatcher executor.
   - `tests/test_supabase_registry.py` expects the registry to query `tool_registry` and `workflow_registry`.
   - These tests must be deliberately migrated alongside the implementation; simply relaxing the environment check would leave the registry and execution path coupled.

## Safe target architecture

- Keep `ToolDispatcher` responsible for policy enforcement, validation, approval, idempotency, durable acceptance, and result persistence.
- Replace the generic `workflow_id` requirement with an execution-target abstraction owned by the application layer.
- Keep n8n as one adapter/target, not as the universal executor.
- Add first-party/local tool execution and versioned API/MCP adapters behind the same trusted execution boundary.
- Keep tenant/user authorization, risk checks, approval snapshots, idempotency, audit, and output validation in the core; adapters must never decide authorization.
- Resolve adapter secrets through secret references/OAuth grants; never store raw credentials in model-visible tool definitions.
- Recovery must use a provider-neutral execution-observation contract. n8n observer becomes one optional implementation.
- Keep n8n optional in environment configuration and startup. Core boot and non-n8n capabilities must not require n8n variables.

## Critical schema/source blocker

Seven canonical historical migrations are still absent from the audited branch. Sibling-branch checks were also performed; the first and multitenant-core migration were specifically confirmed absent from every checked sibling branch:
- `20261116100312_dang_initial_private_schema.sql`
- `20261116100324_dang_security_and_fk_index_hardening.sql`
- `20261116185828_dang_auto_create_profile_on_signup.sql`
- `20261126150525_dang_multitenant_core_v1.sql`
- `20261126150631_dang_rls_hardening_and_fk_delete_scope.sql`
- `20261126150925_dang_rls_tenant_scoping_and_rag_v1.sql`
- `20261126151030_dang_rls_policy_performance_and_fk_indexes.sql`

The sibling branches checked were `feat/tool-execution-core`, `feat/operation-ledger-outbox`, `feat/operation-ledger-outbox-clean`, and `integration/dang-backend-safe-consolidation-2026-11-29`. At minimum, the first and multitenant-core migration were not present in any of their trees.

Do not infer the schema of `tool_registry`, `workflow_registry`, or adjacent security/RLS objects from current application code. Do not synthesize replacement historical migrations or run database repair/push commands. A safe registry migration needs the exact canonical schema source.

## Ordered implementation gates

1. Recover and verify the seven original migrations from a trusted source; compare exact file hashes/content where possible.
2. Write an ADR for the versioned execution-target contract and compatibility strategy.
3. Refactor the generic tool contract and dispatcher adapter boundary without changing authorization/idempotency semantics.
4. Add local/internal adapter tests and prove Agent Core starts with no n8n variables.
5. Make the Supabase registry support the new target configuration only after the canonical schema is verified; retain an explicit legacy n8n compatibility path.
6. Refactor recovery observation behind a provider-neutral interface.
7. Add scheduler deployment design for the operation and recovery batch endpoints; do not activate a scheduler until security, concurrency, and operational gates pass.
8. Run focused unit tests, full API suite, static checks, migrations validation against a disposable environment, and security/RLS regression tests.
9. Only then prepare a reviewed PR for integration. No production migration or deployment is implied by this report.

## Current safety status

- No database migrations executed.
- No Supabase schema or data changed.
- No n8n workflows activated or modified.
- No worker/scheduler activated.
- No billing, secrets, or production configuration changed.
- No merge or deployment performed.
- Tests were not run as part of this source audit; no test-pass claim is made.
