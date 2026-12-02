# Phase 221-H — PostgreSQL 17 Billing and RTDN Contract Test Gate

Date: 2026-12-02  
Repository: `ata205080-design/dang-core`  
Branch: `feature/backend-architecture-alignment`

## Objective

Add executable database contract tests for the two recently corrected billing read/lookup paths and align the focused Google Play SQL workflow with the PostgreSQL 17 target used by the durable-run contract workflow.

## Changes committed

### 1. PostgreSQL version alignment

Updated `.github/workflows/google-play-rtdn-ordering.yml`:
- PostgreSQL service image changed from `pgvector/pgvector:pg16` to `pgvector/pgvector:pg17`.
- Retained the existing disposable fixture and existing billing/RTDN SQL contract sequence.
- Added the latest service-only binding lookup migration after its prerequisite billing/RTDN migrations.
- Added both new SQL contract test steps.

### 2. RTDN binding lookup SQL test

Added `supabase/tests/google_play_rtdn_binding_lookup.sql`.

The test verifies:
- `service_role` has EXECUTE.
- `anon` and `authenticated` do not have EXECUTE.
- PUBLIC does not have EXECUTE in the effective function ACL.
- Correct product/subscription pair returns the expected organization UUID.
- Wrong product and unknown subscription return NULL.
- Malformed identifiers raise SQLSTATE `22023`.
- Direct calls as `anon` and `authenticated` are denied.

The test uses transaction rollback and only inserts disposable fixture rows.

### 3. Billing plan catalog RLS SQL test

Added `supabase/tests/billing_plan_catalog_rls.sql`.

The test verifies:
- Authenticated has SELECT on the plan catalog.
- anon does not have direct SELECT.
- Authenticated can read an active plan.
- Authenticated cannot see an inactive plan through RLS.
- Test data is rolled back.

## Verification boundary

Repository source checks confirm the workflow now references PostgreSQL 17, applies the new binding migration, and invokes both new SQL tests.

**The SQL tests have not yet been executed in this session.** The current execution environment has no PostgreSQL client/server or Docker runtime. The workflow run must provide the runtime evidence; do not mark this gate passed based only on the committed test source.

No manual workflow dispatch was performed. No Supabase project was contacted. No production migration, deployment, merge or worker activation occurred.

## Remaining work

1. Poll the automatic PostgreSQL 17 workflow run and inspect complete logs.
2. Fix any SQL/runtime incompatibilities exposed by the disposable CI database.
3. Add a dedicated API-level test for the billing catalog's dedicated REST method if the focused Python test run does not already cover it.
4. Continue the remaining full Python source/RPC contract scan and effective role/owner checks.
5. Keep Phase 221 open until runtime evidence and the remaining contract matrices are complete.

**Phase 221-H: test harness authored and workflow aligned; runtime gate pending.**
