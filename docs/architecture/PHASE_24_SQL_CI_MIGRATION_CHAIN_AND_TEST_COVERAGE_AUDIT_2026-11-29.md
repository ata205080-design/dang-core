# Phase 24 — SQL CI Migration Chain and Test Coverage Audit
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only inspection of `.github/workflows/python-quality.yml`, the migration baseline guard, disposable PostgreSQL bootstrap, run-step SQL test, and the execution migration files. No workflow, migration, CI setting, database, or production resource was changed. No CI run was triggered.

## 1. Deterministic CI release-gate blocker
The Python Quality workflow runs `python scripts/check_migration_baseline.py --strict` before `pytest`, Ruff, or any SQL migration test. The repository intentionally has seven entries in `docs/database/baseline-migrations.json` but none of the seven exact applied baseline SQL source files. `tests/test_migration_baseline_guard.py::test_strict_release_gate_fails_when_applied_baseline_sources_are_missing` explicitly asserts that this strict command returns exit code 1.
Therefore, once a runner is allocated, the current CI job is guaranteed to stop at the strict baseline check and never reach Python tests, lint, or PostgreSQL SQL tests until the exact seven baseline source files are recovered or the gate is redesigned with an explicit, independently verified baseline attestation. This is a deterministic repository-level blocker, distinct from the earlier Actions failures that occurred before visible runner steps. Do not remove or weaken the strict gate merely to turn CI green.

## 2. Disposable SQL bootstrap is a synthetic schema, not the canonical migration chain
`tests/sql/bootstrap_knowledge_schema.sql` creates a simplified synthetic DANG schema for disposable SQL tests. It defines `organizations`, `agent_runs`, `organization_members`, minimal `private.is_org_member` / `private.has_org_role` functions, and RAG tables. These helper functions do not reproduce the canonical membership/RLS semantics. It is suitable only as a test fixture and must never be treated as an authoritative schema baseline or applied to Supabase.
`supabase/tests/baseline_bootstrap.sql` creates roles and a minimal `auth.uid()` shim but does not restore the full canonical baseline. The CI job currently uses `tests/sql/bootstrap_knowledge_schema.sql` for its SQL chain.

## 3. CI execution-persistence migration coverage is incomplete
The CI job currently applies only:
- `20261126180000_dang_tool_execution_persistence.sql`
- `20261126230000_dang_run_step_recovery.sql`
- `20261126240000_dang_atomic_run_leases.sql`
- `20261128180000_dang_run_step_update_lease_fencing.sql`
It does not apply the intermediate execution migration files `20261126183000`, `20261126190000`, `20261126200000`, `20261126210000`, `20261126220000`, or `20261126233000`.
Consequences: CI does not test the durable approval-request creation/decision/inbox/private snapshot migrations; it does not test the lease-token idempotency replacement; and it does not test the 13-argument workflow-aware `record_agent_run_step` contract. The existing SQL test `supabase/tests/run_step_lease_fencing.sql` calls the 12-argument function and therefore tests the earlier pre-workflow-reference API only.

## 4. Final function signature is not covered by current CI
The full source chain is correct on this point: `20261126233000_dang_run_step_workflow_reference.sql` explicitly drops the 12-argument `record_agent_run_step` function from `20261126230000` and creates the 13-argument workflow-aware function expected by the adapter. Current CI skips `20261126233000`, so it never verifies that final signature. Its SQL test calls the 12-argument function and therefore only tests the pre-workflow-reference API.
Before applying the full chain, the migration test must assert the exact `pg_proc` signatures and grants after all migrations, including the absence of the old 12-argument overload and presence of the 13-argument function. No cleanup migration is indicated by the current source.

## 5. Safe CI repair design — not implemented
Do not fabricate the seven historical baseline SQL files and do not bypass the strict gate. The safe sequence is:
1. Recover exact baseline SQL from the original trusted migration source or deployment artifact and verify checksums/provenance.
2. If exact historical files cannot be recovered, design a signed/recorded baseline attestation process that verifies the canonical live migration ledger plus a separately reviewed schema contract. This must not claim to replay historical SQL or silently mark missing source as present.
3. Create a dedicated disposable SQL integration harness that starts from a reviewed canonical baseline fixture, then applies all ten execution migrations in timestamp order plus the later forward-only lease-fencing migration.
4. Add SQL tests for approval creation, pending inbox, self-approval rejection, immutable approved execution snapshots, actor/tenant idempotency, same-key/different-payload conflict, concurrent reservation, lease expiry and fencing, 12-vs-13 argument function inventory, and workflow reference persistence.
5. Separate source-replay CI from canonical-baseline provenance CI so a missing historical artifact is visible as a release blocker without preventing unrelated unit/lint feedback. Keep deployment/release gate red until baseline provenance is resolved.
6. Only after these tests run successfully on an isolated disposable database may a canonical migration plan be prepared for explicit approval.

## 6. Environment availability
The current execution environment has no `psql`, PostgreSQL server, or Docker binary available. The previously observed GitHub Actions runner failures did not expose a test step or logs. Accordingly, no local SQL replay, pytest, Ruff, or CI execution is claimed in this phase.

## Evidence limits
This is a source and pipeline audit. It confirms the deterministic strict-gate behavior from the checked-in test and CI order, and confirms the SQL files CI currently references. It does not prove a successful full migration replay or any production database readiness.