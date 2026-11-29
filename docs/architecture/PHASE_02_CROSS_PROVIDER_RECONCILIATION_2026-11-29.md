# Phase 02 — Cross-Provider Identity and Schema Reconciliation (Read-only)

**Date:** 2026-11-29  
**Branch:** `integration/dang-backend-safe-consolidation-2026-11-29`

## New verified findings

### Supabase project identity discrepancy — BLOCKER

The connected Supabase account's `list_projects` call returned exactly one visible project:
- Name: `DANG`
- Project ref: `xxcofgrqofonjqrckkze`
- Status: `ACTIVE_HEALTHY`
- Region: `eu-central-1`
- Created: `2026-11-16T09:23:39.520559Z`

This does not match the previously designated canonical project ID `iljeopryjyrngdyzifgz`. Direct read-only calls to that previously designated ID (`get_project`, `list_migrations`, `list_tables`) returned permission denied. Do not silently replace the canonical ID with the newly visible `xxcofgrqofonjqrckkze`, and do not mutate either project. The owner must reconcile which Supabase project is truly canonical and grant the necessary read-only access.

### Neon production/validation schema divergence — CONFIRMED

Read-only schema diff for Neon project `dang-enterprise`, database `neondb`:
- Production branch: `br-blue-grass-bgorm7vy`
- Validation branch: `br-lively-bird-bgtshqql`

The validation branch contains the DANG application schemas `dang` and `dang_private`, plus `neon_auth`, and a large application schema diff compared with Production. The production branch's earlier read-only inventory showed no DANG application schema objects. The exact diff was returned by Neon; it is not a guessed count. No schema promotion, branch reset, merge, or data copy was performed.

This is a topology/configuration issue to classify, not authorization to move data. Need determine whether Neon is intended as an isolated Gateway/Auth test environment or an active DANG runtime dependency. Canonical product identity/data authority remains unresolved until reconciled against Supabase.

### Cloudflare

The Cloudflare account identity call succeeded, but the available read-only call did not establish Worker script bindings, routes, Durable Object namespace bindings, or deployment versions. No Cloudflare resources were changed.

## Supabase permissions / advisor access

- `list_projects` succeeded and returned the DANG project above.
- Project details, migration inventory, and table inventory for the previously designated canonical ID were denied.
- Security/performance/health advisor calls also failed due authorization.
- No schema, row, migration, key, or policy was read or modified.

## Phase 02 gate

**BLOCKED — identity ownership must be reconciled before any cross-provider wiring change.**

Required:
1. Confirm the intended canonical Supabase project ID from the account owner and restore read-only access.
2. Confirm Neon production branch purpose and whether its empty application schema is intentional.
3. Confirm whether Neon Auth is test-only or part of runtime; align issuer/JWKS claims with the canonical identity provider without changing active services.
4. Inspect Cloudflare test Worker bindings and deployment source read-only; do not deploy.
5. Only after these are evidenced, test a valid signed user request end-to-end.

No Supabase migration, Neon schema/branch change, Cloudflare deployment, n8n activation, PR merge, or production deployment was performed.
