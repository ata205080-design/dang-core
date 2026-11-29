# Phase 23 — Execution Migration Source Recovery and Compatibility Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only GitHub branch/tree/source inspection plus read-only canonical Supabase catalog inspection. No SQL was applied, no file was changed outside this documentation record, no workflow was activated, and no deployment or PR merge occurred.

## 1. Correction and source recovery result
The ten execution-persistence migration source files were located in the repository. They are present on the current integration branch and the audit/idempotency-implementation-gap branch with matching Git blob SHAs. The earlier Phase 22 statement that exact sources must be recovered should now be read as: the ten feature migration sources are available; the seven already-applied canonical baseline migration SQL bodies are still missing.
All 12 existing branches were checked by recursive Git tree inspection. None contains SQL files with the seven canonical baseline timestamp prefixes from `docs/database/baseline-migrations.json`. The `main` branch is still the initial minimal tree and has no feature migration chain.

## 2. Canonical migration baseline remains incomplete
`docs/database/baseline-migrations.json` identifies seven applied baseline migrations for project `xxcofgrqofonjqrckkze` (versions 20261116100312, 20261116100324, 20261116185828, 20261126150525, 20261126150631, 20261126150925, 20261126151030). The live migration ledger matches those seven entries. The exact SQL bodies are not present in any of the 12 inspected branches.
The canonical project currently has 14 public application tables. `agent_runs` has primary key `id`, unique `(organization_id, request_id)`, and its status constraint; it does not currently have the composite unique `(organization_id, id)` constraint required by the pending composite foreign keys. The first execution migration adds that constraint. This is a legitimate additive prerequisite, not a reason to synthesize or rewrite the live baseline.

## 3. Ten execution migrations and ordered responsibilities
1. `20261126180000_dang_tool_execution_persistence.sql`: adds the `(organization_id,id)` unique key, approval_requests, agent_run_steps, execution_idempotency, RLS/grants, and initial idempotency RPCs.
2. `20261126183000_dang_approval_request_creation.sql`: adds pending-action uniqueness and the initial seven-argument create_approval_request RPC.
3. `20261126190000_dang_approval_decisions.sql`: authenticated JWT-based approval decision RPC with active org role and requester/approver separation.
4. `20261126200000_dang_approval_inbox.sql`: authenticated tenant-scoped pending approval inbox.
5. `20261126210000_dang_private_approval_execution_payloads.sql`: adds service-only approval_execution_payloads, drops the seven-argument create_approval_request and replaces it with an eight-argument variant that stores the exact execution snapshot; adds approved snapshot retrieval.
6. `20261126220000_dang_idempotency_lease_fencing.sql`: adds lease_token, reclaims expired reservations with a new token, and replaces terminal completion RPC with fencing-token enforcement.
7. `20261126230000_dang_run_step_recovery.sql`: adds run-step execution evidence and recovery RPCs.
8. `20261126233000_dang_run_step_workflow_reference.sql`: adds workflow_id to run steps and a new workflow-aware record_agent_run_step signature.
9. `20261126240000_dang_atomic_run_leases.sql`: adds agent_run_leases, atomic claim/renew/release RPCs, and an active-lease trigger on run-step writes.
10. `20261126250000_dang_recovery_candidate_source.sql`: adds service-only tenant-tagged recovery candidate discovery.

## 4. Confirmed source compatibility issue: stale function overload
Migration 20261126230000 defines `public.record_agent_run_step` with the original 12-argument signature. Migration 20261126233000 uses `CREATE OR REPLACE FUNCTION` with an additional `p_workflow_id` argument (13 arguments), but does not drop the old 12-argument signature. PostgreSQL treats the changed argument list as a different overload; `CREATE OR REPLACE` does not replace a function with a different identity signature.
Result: after applying both migrations, both overloads remain. The Python `SupabaseExecutionPersistence.record_run_step` adapter sends `p_workflow_id` and uses the 13-argument version. The old 12-argument service-role function remains callable and omits the workflow reference. The later active-lease trigger still applies to writes, so this is not by itself a demonstrated lease bypass; it is stale API surface and can create divergent persistence behavior. Before any application, either explicitly drop/revoke the old overload in a forward-only migration or document and test why it must remain. Do not edit historical migrations that may already have been applied elsewhere.

## 5. Existing actor-scoped idempotency gap remains
The current execution migration's uniqueness key is `(organization_id, idempotency_key)`. The existing implementation-gap audit records that the intended broader idempotency identity is `(organization_id, actor_user_id, operation_type, idempotency_key)`. The current tool-level fingerprint includes actor identity in the request fingerprint in the dispatcher, but the persistence uniqueness key itself does not. This needs a deliberate forward-only design decision and concurrency tests; do not silently change the historical migration.

## 6. Source/live contract status
Live catalog inspection previously confirmed that the canonical project does not yet contain `approval_requests`, `approval_execution_payloads`, `agent_run_steps`, `execution_idempotency`, `agent_run_leases`, or the RPCs called by `SupabaseExecutionPersistence`. The ten feature migrations are therefore source-only/unapplied. `tool_registry` and `workflow_registry` exist but contain zero rows. The live `agent_runs` base table and seven-entry migration ledger remain intact.

## 7. Release gate and safe next sequence
1. Recover the exact seven baseline SQL files from the original Supabase migration source, a verified backup, or the original trusted deployment artifact. The current schema snapshot and generated candidate SQL are not substitutes for historical source.
2. Replay the seven exact baseline migrations plus the ten execution migrations in a disposable Supabase project/branch. Check every function identity signature, overloaded function, grant, RLS policy, trigger, composite FK, and rollback boundary.
3. Add a forward-only cleanup migration proposal for the stale 12-argument run-step function if confirmed unnecessary, and a separate actor-scoped idempotency migration proposal. Do not apply either to canonical yet.
4. Run concurrent reservation, actor/tenant isolation, approval self-approval, approval snapshot immutability, lease expiry/reclaim, stale-token rejection, run-step recovery, and workflow reference tests.
5. Only after exact baseline recovery, clean replay, staging replay, and explicit user approval may a canonical migration plan be prepared. Do not apply canonical migrations as part of this phase.

## Evidence limits
This phase proves the feature migration files exist and records source-level compatibility findings. It does not prove that the migration chain has been replayed successfully in a disposable PostgreSQL/Supabase environment, and it does not authorize or perform canonical database changes.