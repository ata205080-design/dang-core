# Phase 27 — Disposable Supabase Baseline Fixture Verification
Date: 2026-11-29
Branch: integration/dang-backend-safe-consolidation-2026-11-29

## Scope and safety
Read-only inspection of PR1's generated schema candidate, catalog snapshot, restore guide, baseline bootstrap, historical CI run 444, and current canonical Supabase catalog counts. No source was changed outside this document; no database, branch, migration, workflow, CI run, or production setting was mutated.

## 1. A disposable baseline fixture already exists
PR1 branch `feature/google-rag-ingestion-completion` contains `supabase/baseline/generated-candidate-2026-11-28.sql` and `supabase/baseline/catalog-snapshot-2026-11-28.json`. The SQL candidate is explicitly labelled as generated from a read-only live catalog snapshot, not historical migration SQL and not approved for direct production application. The snapshot contains catalog metadata only, no customer rows, auth users, storage objects, secrets, or project settings.
The candidate intentionally omits table grants and ALTER DEFAULT PRIVILEGES because the live baseline includes broad TRUNCATE grants to anon/authenticated. It includes a test bootstrap for disposable Supabase-compatible PostgreSQL roles/auth.uid().

## 2. Candidate structure still matches the live canonical catalog
Current read-only catalog query on canonical project `xxcofgrqofonjqrckkze` returned the same top-level inventory counts recorded in the 2026-11-28 snapshot and candidate CI assertions: 14 public tables, 75 public constraints, 48 public indexes, 48 public RLS policies, 8 public/private functions, and 11 public/auth triggers.
This count match supports using the candidate as a disposable schema fixture, but counts alone do not prove every object definition is identical. The candidate must remain a reviewed test fixture, never a substitute for the original seven historical migrations.

## 3. Historical CI evidence is now independently verified
GitHub Actions run 444 (`46152974983`) on PR1's merge commit `0a74556ff87ee059c9a0c4f7582151504ea2caa9` completed successfully. Its job `141003403139` shows all 11 steps completed successfully, including `Test generated Supabase baseline on isolated PostgreSQL` and `Run test suite`. The decoded job log confirms the PostgreSQL 17 + pgvector service was started and healthy.
This verifies the generated candidate can be restored and counted in an ephemeral PostgreSQL 17 CI database and that the separate knowledge migrations/contracts in that PR's workflow passed. It does NOT verify the ten execution-persistence migrations, their approval RPC chain, or the full execution adapter contract.

## 4. Important test-harness gap before reusing the candidate for execution migrations
The generated candidate intentionally omits all table grants and default privileges. Its CI run only checked schema object counts and applied the knowledge migration pair. The execution-persistence SQL tests must not assume Supabase's production default grants exist in this fixture.
Before replaying execution migrations, add a clearly isolated test-only least-privilege grant overlay for the exact roles/tables/functions required by the SQL tests. Keep this overlay outside the candidate DDL and never reuse it on canonical Supabase. Add assertions that no broad TRUNCATE grant or unexpected PUBLIC function execute grant is introduced.
The bootstrap currently creates `anon`, `authenticated`, `service_role`, `auth.users`, and `auth.uid()`. It does not by itself recreate a full Supabase Auth service, Storage, API gateway, or all managed role attributes. The harness therefore proves PostgreSQL schema contracts only, not a full hosted Supabase deployment.

## 5. Safe next test sequence
1. Pin the exact PR1 fixture commit and candidate SHA; do not merge PR1 wholesale.
2. Copy only the reviewed candidate SQL, snapshot, and disposable bootstrap into an isolated test harness on the safe integration branch, with provenance metadata and explicit `NOT HISTORICAL / TEST ONLY` labels.
3. Add a test-only grants overlay after schema restore; assert table grants, function EXECUTE ACLs, RLS state, policy counts, and absence of unsafe TRUNCATE/PUBLIC grants.
4. Apply all ten execution migrations in timestamp order plus `20261128180000_dang_run_step_update_lease_fencing.sql`.
5. Add SQL integration tests for the final 13-argument run-step function, lease-token idempotency, approval snapshot persistence, authenticated approval decisions/inbox, actor/tenant key semantics, and lease fencing.
6. Keep the strict canonical baseline provenance gate separate and red until the exact seven original SQL artifacts are recovered or a formally approved new-baseline/attestation process replaces historical replay claims.

## 6. Cost and environment boundary
A new Supabase development branch from the canonical project is not free by assumption; the Supabase connector requires cost estimation and explicit user approval before branch creation. No branch was created. GitHub Actions run 444 is historical evidence from PR1 and does not establish that the current integration branch can allocate a runner today.

## Evidence limits
This phase verifies the existence and declared safety limits of the candidate, current live object counts, and the actual successful historical PR1 job steps/log. It does not claim that execution-persistence migrations were applied to any disposable database or that canonical baseline provenance is recovered.