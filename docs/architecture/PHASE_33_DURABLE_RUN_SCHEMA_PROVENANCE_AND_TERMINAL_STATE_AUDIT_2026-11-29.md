# Phase 33 — Durable Run Schema Provenance and Terminal-State Gap Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only inspection of the repository migration tree at commit b4aa39be0eb638fc65ec6664396601ba66e92ba5, the seven-migration baseline manifest, migration README, disposable SQL bootstrap, run/step persistence migrations, Supabase persistence adapter, recovery coordinator/worker/action handler, and active API/AgentCore composition.

No code, SQL, database, CI, n8n, Cloudflare, or production configuration was changed. No tests were executed. No canonical Supabase connection or schema mutation was performed.

## 1. Run foundation exists in canonical history but its source is missing
The baseline manifest identifies seven applied canonical migrations, including:
- 20261126150525 dang_multitenant_core_v1
- 20261126150631 dang_rls_hardening_and_fk_delete_scope
- 20261126150925 dang_rls_tenant_scoping_and_rag_v1
- 20261126151030 dang_rls_policy_performance_and_fk_indexes

The exact original SQL files for these seven applied migrations are absent from the repository. The migration README explicitly prohibits reconstructing them from the live schema.

The disposable SQL fixture defines a minimal `agent_runs` shape with:
- id, organization_id, agent_id, user_id
- request_id text
- status text
- request_summary/result_summary
- model/token/latency/error fields
- metadata jsonb
- created_at/finished_at
- unique (organization_id, request_id)

This fixture is intentionally minimal and is not the production schema or an authoritative baseline. It can guide test expectations only; it cannot authorize a production-compatible migration design.

## 2. Existing migrations depend on the baseline run schema
The execution persistence migration adds a unique (organization_id, id) key to `agent_runs`, then creates step and approval tables with composite foreign keys into `agent_runs`.
The lease migration references `agent_runs(organization_id, id)` and updates its `status`.
The recovery candidate query filters `agent_runs.status` to `queued` or `running`.

These feature migrations therefore depend on the exact canonical baseline constraints, status conventions, RLS, triggers, and metadata behavior. Since the original seven SQL bodies are absent, a new run-creation/finalization migration cannot safely be authored by guessing.

## 3. No run lifecycle create/finalize operation is exposed by the adapter
`SupabaseExecutionPersistence` exposes:
- claim_run / renew_run_lease / release_run_lease
- reserve_idempotency / complete_idempotency
- record_run_step / get_run_resume_state
- approval operations

It does not expose a create-or-get Agent Run operation, immutable plan persistence, run-status transition, terminal completion, or request-fingerprint conflict check.

The active `/v1/agent/run` route still calls AgentCore without creating a durable run. AgentCore plans and dispatches directly.

## 4. Recovery can verify a step but cannot close the parent run
The recovery action handler can independently verify an external effect and persist that step as `succeeded`. It does not transition the parent `agent_runs` row to a terminal state or persist the plan's completion.

When all persisted steps are already complete, the coordinator returns `CONTINUE_AFTER_COMPLETED`. The configured action handler defers that action because it only implements `VERIFY_EXTERNAL_RESULT`.

The candidate query selects queued/running runs with no live lease. The worker releases its lease after processing. Without a parent-run terminal transition, an otherwise fully verified run can remain `running` and be discovered again in later recovery batches. This is a lifecycle closure gap, not a reason to enable the scheduler.

## 5. Important state-machine constraints
A complete run lifecycle needs explicit, tenant-scoped, lease-fenced transitions:
- queued -> running (claim)
- running -> awaiting_approval
- awaiting_approval -> queued/running only after a valid approval decision
- running -> succeeded only when all required steps are terminal and verified
- running -> failed/rejected only with a defined terminal policy
- ambiguous external outcome -> manual_review / blocked, never blind retry

The exact allowed status values and current production constraints must be read from recovered authoritative baseline SQL or verified canonical metadata before writing a migration. The test fixture alone is insufficient.

## 6. Safe next sequence
1. Recover the exact seven baseline SQL files from authoritative source control or verified backup; do not generate replacements.
2. Reconcile canonical schema constraints, triggers, RLS, grants, and status values with the complete migration chain in a disposable PostgreSQL environment.
3. Define the Agent Run create-or-get and request-fingerprint contract against the confirmed schema.
4. Define immutable plan snapshot storage and lease-fenced run transition RPCs.
5. Add adapter contracts and tests before wiring AgentCore.
6. Add terminal closure after verified step completion, plus recovery tests proving completed runs disappear from candidate discovery.
7. Validate all migrations and integration behavior in a disposable database before seeking any production approval.

## 7. Explicit preservation gates
- No canonical Supabase migration was applied.
- No new migration was created.
- No Supabase setting, table, policy, or data was changed.
- No n8n workflow was activated or edited.
- No recovery scheduler was enabled.
- No code or production deployment was changed.

## Evidence boundary
The disposable fixture is not treated as production schema. The missing baseline SQL provenance is a hard blocker to safely authoring schema mutations. This is a source-level audit, not a live schema verification or runtime test.
