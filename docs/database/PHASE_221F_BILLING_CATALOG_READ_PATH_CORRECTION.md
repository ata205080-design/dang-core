# Phase 221-F — Billing Catalog Read-Path Correction and Expanded Python Scan

Date: 2026-12-02  
Repository: `ata205080-design/dang-core`  
Branch: `feature/backend-architecture-alignment`  
Starting parent: `b4d8457fe5fc824889577fd6159fe09e68031c76`

## Expanded Python source review

Continued targeted review across API routes, billing, privacy, knowledge, runtime factories, workers, tool execution, recovery, providers, integrations and model/planner modules.

The scan confirms the application routes persistence through the shared `SupabaseRestClient` and typed RPC adapters; the remaining reviewed model/provider/guardrail/adapter modules did not expose direct SQL drivers or raw PostgREST paths. The review remains static and is not a claim that every Python source file and every indirect call path has been exhaustively audited.

## Confirmed billing catalog defect

The authenticated `GET /v1/billing/plans` endpoint queried `billing_plans` without an `organization_id` filter. This is intentionally a global catalog: the table has RLS enabled and the `billing_plans_select_active` policy permits authenticated users to see only rows where `is_active` is true.

However, `SupabaseRestClient.select_many` deliberately rejects all reads lacking `organization_id`. The endpoint therefore failed before issuing the intended RLS-scoped request.

This is distinct from tenant-scoped subscription and ledger reads, which correctly include `organization_id` and must remain unchanged.

## Implemented correction

### Dedicated constrained client method

Added `SupabaseRestClient.select_active_billing_plans(access_token=...)`.

Properties:
- Fixed table path: `billing_plans`; caller cannot supply a table identifier.
- Fixed projection of approved public catalog fields.
- Fixed `is_active=eq.true` filter.
- Fixed ordering and 100-row maximum.
- Requires a verified user access token and sends that token as the Authorization bearer, so the existing authenticated RLS policy remains in force.
- Rejects malformed or oversized response bodies.
- Does not use the service credential as the Authorization identity.

The generic `select_one` and `select_many` methods retain their mandatory `organization_id` filter. No general bypass was introduced.

### API and test changes

- `apps/api/src/dang/billing/api.py` now calls the dedicated method.
- `tests/test_billing_catalog_api.py` fake was updated to model that method.
- Added `tests/test_supabase_rest_billing_catalog.py` with MockTransport tests for the fixed table/projection/filter, user bearer token, required token, and oversized payload rejection.

## Relationship to the RTDN correction

The preceding Phase 221-E correction remains in place:
- RTDN organization resolution uses a narrow service-role-only RPC.
- The generic REST client continues rejecting unscoped table reads.
- The new global billing catalog method is separately constrained to one public, active-only catalog and caller RLS identity.

These are deliberately different trust boundaries and are not combined into a generic unscoped-read API.

## Verification status

- Source files and tests were committed to the feature branch.
- Runtime tests were not executed in this session.
- No workflow run has been manually triggered.
- PostgreSQL 17 migration replay and effective RLS/grant tests remain outstanding.
- No Supabase project was contacted and no live database was modified.

## Remaining Phase 221 gates

1. Execute the focused billing catalog and RTDN tests through the normal CI workflow.
2. Run the full Python suite.
3. Validate the billing catalog under authenticated RLS and confirm inactive plans remain invisible.
4. Validate the RTDN lookup role matrix: service_role allowed; PUBLIC, anon and authenticated denied.
5. Finish the full-tree dynamic RPC/table path scan and generated SQL signature comparison.
6. Reconcile all grants, function owners, extensions, constraints and platform resources on disposable PostgreSQL 17/Supabase-compatible infrastructure.

**Phase 221 remains open.** No baseline implementation, merge, production migration, deployment or worker activation is authorized by this report.
