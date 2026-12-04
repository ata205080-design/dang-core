# Phase 234 — Clean-Install Baseline Content Gate

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Verified code head: `cd95cce55e900a929a23f6546286be8e59ce652a`

## Implemented

Extended `deployment_baseline_content_contract_error` in `apps/api/src/dang/database/migration_baseline.py`. A deployment baseline marked ready is now rejected unless the separate baseline artifact contains:

1. All 14 canonical core public tables:
   - `agent_runs`, `agents`, `audit_events`, `conversations`, `departments`,
   - `knowledge_chunks`, `knowledge_documents`, `messages`,
   - `organization_members`, `organizations`, `profiles`,
   - `tool_registry`, `user_settings`, `workflow_registry`.
2. Explicit RLS enablement for each of those 14 tables.
3. Explicit `CREATE EXTENSION` declarations for `pgcrypto` and `vector`.
4. Least-privilege default ACL revokes for objects created by role `postgres` in schema `public`:
   - Tables: revoke all from `anon`, `authenticated`, and `service_role`.
   - Functions: revoke execute from `PUBLIC`, `anon`, `authenticated`, and `service_role`.
   - Sequences: revoke all from `anon`, `authenticated`, and `service_role`.

The validator strips SQL comments before checking, validates the deployment path through the existing safe-path gate, and fails closed if any required contract is absent. Quoted and unquoted extension identifiers are supported.

The contract reflects the current canonical catalog inventory and Supabase's documented least-privilege guidance for default privileges. It does not assert that every application role should permanently lack access: the baseline must add explicit, narrowly scoped grants for approved tables and RPCs after defining the access model.

## Storage boundary

The read-only canonical audit found:
- `storage.objects` has RLS enabled.
- No Storage buckets and no Storage policies currently exist in the canonical project.
- The active knowledge feature migration `20261126260000_dang_knowledge_persistence_and_retrieval.sql` creates the private `dang-knowledge` bucket and tenant-scoped object policies. These are feature-owned resources and must be applied in the ordered feature migration chain after the clean-install baseline, not fabricated as platform-managed baseline objects.

## Tests

Added tests for:
- Ready baseline missing the default ACL contract.
- Ready baseline with the full table/RLS/extension/default-ACL contract.
- Comment-only ACL text not satisfying the contract.
- Missing canonical core table blocking readiness.
- Quoted extension names.
- Existing path and active-baseline gates remain in place.

## CI evidence

All three required workflows passed on `cd95cce55e900a929a23f6546286be8e59ce652a`:

| Workflow | Run ID | Result |
|---|---:|---|
| Python Quality | 47156425462 | success |
| Google Play RTDN Ordering SQL | 47156425142 | success |
| Squid Egress Proxy Runtime | 47156425332 | success |

Python Quality reported:
- 1,191 tests passed.
- Ruff: all checks passed.
- 85 SQL contract tests passed.
- The active 53-migration inventory and dependency scanner completed.

## Gate

**Phase 234 baseline content-gate implementation and CI: PASS.**
**Authoritative clean-install baseline source: NOT CREATED / NOT READY.**
**Full clean-install replay: NOT YET PERFORMED.**

No canonical database was changed. No migration was applied. No live privileges were modified. No PR was merged and no deployment occurred.

Next: classify baseline function dependencies and reconstruct the intended core schema from a complete, fresh catalog export; do not copy the disposable reconstructed candidate into the authoritative baseline.
