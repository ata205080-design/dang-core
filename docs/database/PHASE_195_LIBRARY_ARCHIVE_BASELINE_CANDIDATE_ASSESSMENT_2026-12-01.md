# Phase 195 — Library Archive and Historical SQL Candidate Assessment

Date: 2026-12-01
Repository: `ata205080-design/dang-core`
Working branch: `feature/backend-architecture-alignment`
Audited PR: #7
Scope: read-only review of prior Library artifacts and GitHub PR metadata. No database or application changes.

## Executive result

The Library contains several DANG SQL design drafts and multiple DANG ZIP archives, but none qualifies as an authoritative source for the seven missing canonical Supabase baseline migrations.

The original seven files remain unrecovered. Do not copy, rename, or adapt the candidate SQL drafts into the canonical migration history.

## Candidate SQL files inspected

The following Library artifacts were read:

- `/DANG/001_DANG_CORE_SCHEMA_REVIEWED.sql`
- `/DANG/002_DANG_SECURITY_HARDENING_REVIEWED.sql`
- `/DANG/003_DANG_GATEWAY_IDENTITY_REVIEWED.sql`
- `/DANG/004_DANG_SIGNED_GATEWAY_CONTEXT_DRAFT.sql`
- `/dang_migration_001_core_schema.sql`
- `/dang_migration_001_core_schema_REVISED.sql`
- `/dang_migration_002_security_hardening.sql`
- `/003_gateway_identity_bootstrap.sql`

These files are explicitly marked as design/review drafts or are documented for a different DANG PostgreSQL/Neon architecture. They create/use a separate `dang` schema, tenant-oriented tables and gateway identity/session context. They do not have the seven canonical migration version identifiers and do not match the live Supabase `public` schema migration chain.

Some drafts explicitly say NOT EXECUTED / DO NOT RUN pending review. They are not byte-for-byte evidence of the missing Supabase migrations.

## ZIP archive inspection

Five prior Library archives were materialized for read-only inspection:

- `dang (1).zip`
- `dang (2).zip`
- `dang (2)(1).zip`
- `dang (2)(2).zip`
- `dang (2)(3).zip`

Their ZIP central directories were inspected. None contains a `.sql` file or a path containing `migration`. They therefore do not provide the missing baseline SQL sources.

No archive was modified or re-uploaded. The materialized copies were only used for inspection.

## Exact missing canonical migration identities

1. `20261116100312_dang_initial_private_schema.sql`
2. `20261116100324_dang_security_and_fk_index_hardening.sql`
3. `20261116185828_dang_auto_create_profile_on_signup.sql`
4. `20261126150525_dang_multitenant_core_v1.sql`
5. `20261126150631_dang_rls_hardening_and_fk_delete_scope.sql`
6. `20261126150925_dang_rls_tenant_scoping_and_rag_v1.sql`
7. `20261126151030_dang_rls_policy_performance_and_fk_indexes.sql`

The canonical migration ledger records these versions, but the original SQL bodies were not found in the candidate Library files or inspected ZIP archives.

## PR and CI verification

PR #7 remains:
- open
- Draft
- unmerged
- base: `feature/dang-core-google-audio-integration`
- head: `feature/backend-architecture-alignment`
- head SHA: `d876275edd585a175f4f5d82bfbbc59b1bc075cd`

All three PR-triggered workflows for this exact head completed successfully:
- Python Quality #3894 — success
- Durable Run PostgreSQL Contract #240 — success
- Squid Egress Proxy Runtime #1354 — success

These are CI results on the PR head and do not change the production migration gate.

## Required recovery action

The remaining authoritative recovery path is external to the inspected repository and Library candidates:

1. On the original development workstation, search the original DANG Core workspace, local Git object database, editor history, terminal history, and local backups for the seven exact filenames or version IDs.
2. If the files are recovered, preserve original bytes and filenames; record SHA-256 hashes and provenance (source path, repository/ref or backup identity, and recovery timestamp).
3. Compare each recovered file with any trusted archived copy and review its effects against the canonical live catalog. Catalog comparison is corroboration, not a substitute for provenance.
4. Only then replay the complete ordered chain on disposable PostgreSQL 17.

If the original workstation is unavailable, obtain a verified source archive from its owner or backup system. Do not substitute the unrelated Neon drafts, schema dumps, placeholders, or reconstructed SQL.

## Safety and completion status

- Baseline recovery: **BLOCKED / NOT RECOVERED**.
- Canonical Supabase: unchanged; read-only audit only.
- No migration, DDL, DML, grant, policy, or production setting was changed.
- No merge, deploy, or AgentCore Durable Run wiring was performed.
- PR #7 remains open, Draft, and unmerged.
