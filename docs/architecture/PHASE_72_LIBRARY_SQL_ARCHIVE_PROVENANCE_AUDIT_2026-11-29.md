# Phase 72 — Library SQL Archive Provenance Audit

Date: 2026-11-29

## Purpose

Re-check the user's available file Library for possible recovery copies of the seven missing canonical Supabase baseline migrations, without modifying or applying any SQL.

## Files discovered

The Library contains, among other items:

- `001_DANG_CORE_SCHEMA_REVIEWED.sql`
- `dang_migration_001_core_schema_REVISED.sql` (including a duplicate/revised copy)
- `004_DANG_SIGNED_GATEWAY_CONTEXT_DRAFT.sql`

Their own headers and contents establish that these are not the missing canonical migration sources for the current Supabase-backed API:

1. The two Migration 001 files explicitly label themselves as reviewed/review drafts that were not executed / must not be applied until migrations 001–003 are jointly reviewed.
2. They create and operate in a separate PostgreSQL schema named `dang` (for example `dang.organizations`, `dang.memberships`, `dang.tasks`, and `dang.documents`) and use a tenant_id schema design.
3. Their deployment notes target PostgreSQL with pgvector and explicitly warn not to run against Neon until the prerequisite migrations pass review/preflight.
4. The Migration 004 draft depends on the earlier `dang.*` objects and roles such as `dang_security_owner` and `dang_gateway`. Its header says it was applied only on an isolated DANG validation branch and that runtime authentication tests remain pending.
5. The active backend's inspected persistence adapter instead calls Supabase RPCs and the canonical baseline reconciliation is for the current `public` schema. The archive files do not establish that they are byte-for-byte or semantically equivalent to any of the seven missing dated migration files.

## Decision

These Library files are useful historical architecture artifacts, but they are not accepted as authoritative recovery material for:

- `20261116100312_dang_initial_private_schema.sql`
- `20261116100324_dang_security_and_fk_index_hardening.sql`
- `20261116185828_dang_auto_create_profile_on_signup.sql`
- `20261126150525_dang_multitenant_core_v1.sql`
- `20261126150631_dang_rls_hardening_and_fk_delete_scope.sql`
- `20261126150925_dang_rls_tenant_scoping_and_rag_v1.sql`
- `20261126151030_dang_rls_policy_performance_and_fk_indexes.sql`

Do not rename, copy, adapt, concatenate, or apply these older `dang.*` drafts to the current Supabase project or use them to clear the strict migration source gate. Doing so would conflate distinct schema generations and database targets.

## Result

- Library search produced historical SQL candidates, but no authoritative copy of the seven required files was established.
- No SQL was generated, copied into the migrations directory, executed, or applied.
- No Supabase, Neon, n8n, Cloudflare, payment, secret, or production setting was changed.
- This is a provenance audit only; no runtime verification or release freeze is claimed.

## Next safe recovery sources

Continue searching only for exact original migration artifacts from the developer machine, verified original Git clone/bundle, trusted database backup/export, or CI/release artifact that preserves the exact original bytes and provenance.

## CI retry observation

The push of this audit document triggered the existing CI workflows. The latest inspected run (`46270107378`) and its single retry both completed as failures within seconds. On the retry, both jobs again reported `runner_id=0`, an empty runner name, and no executed steps. This confirms the problem is still before job-step execution; it does not identify whether the cause is repository Actions configuration, account quota, runner service availability, or another GitHub-side condition. No conclusion about test correctness can be drawn from these runs.
