# Phase 54 — Migration Chain Reconciliation

## Status: source audit and integration-branch correction; not deployment-approved

### Findings

1. The repository has 41 timestamped SQL migration files in `supabase/migrations` at the time of this audit. The migration README previously hard-coded a count of 33; that stale count was removed so inventory is not misleading.
2. The canonical baseline manifest lists seven already-applied migrations. Exact source files for all seven are absent from this branch. The baseline guard is intentionally fail-closed in strict mode. These files must be recovered from authoritative Git history or verified backups; they must not be reconstructed from the live schema.
3. The run-step workflow reference was already introduced in the ordered follow-up migration `20261126233000_dang_run_step_workflow_reference.sql`, after the base migration `20261126230000_dang_run_step_recovery.sql`.
4. The Phase 53 patch had placed the same column and RPC parameter in the earlier base migration. Replaying both migrations would attempt to add the column twice and create the same function signature twice.

### Corrections

- Restored `20261126230000_dang_run_step_recovery.sql` exactly from its pre-Phase-53 parent revision.
- Kept workflow reference schema changes in the existing follow-up migration.
- Hardened that follow-up migration to reject empty workflow IDs and IDs longer than 128 characters.
- Corrected the Phase 53 source-contract test to inspect the ordered follow-up migration, not the base migration.
- Corrected the contract test's function matcher to accept both `CREATE FUNCTION` and `CREATE OR REPLACE FUNCTION`.
- Updated the test assertion to match the migration's existing-value-preserving upsert semantics.
- Removed the stale hard-coded migration count from the migration README.

### Verified source inventory

- Base run-step migration does not add `workflow_id`.
- Follow-up workflow-reference migration adds `workflow_id`, changes the RPC signature, and projects the field in resume-state output.
- Adapter sends `p_workflow_id`.
- Persistence test asserts the workflow ID parameter is sent.
- Seven baseline source paths are absent from the integration branch.

### Safety boundary

- All changes are confined to `integration/dang-backend-safe-consolidation-2026-11-29`.
- No canonical Supabase migration was applied.
- No live database, data, RLS policy, n8n workflow, Cloudflare Worker, secret, scheduler, or deployment was changed.
- No tests or PostgreSQL migration replay have been executed in this phase.
- The migration chain remains blocked for canonical deployment until all seven exact baseline sources are recovered and the complete ordered chain passes disposable PostgreSQL replay and staging verification.
