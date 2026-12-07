# DANG Database Migration Reconciliation

## Canonical project and live inventory

- Supabase project: DANG
- Project reference: xxcofgrqofonjqrckkze
- PostgreSQL: 17.11
- Inspection date: 2026-12-07
- Inspection was read-only; no schema or data was changed.

The live supabase_migrations.schema_migrations ledger records these seven applied baseline versions:

| Version | Migration |
| --- | --- |
| 20261116100312 | dang_initial_private_schema |
| 20261116100324 | dang_security_and_fk_index_hardening |
| 20261116185828 | dang_auto_create_profile_on_signup |
| 20261126150525 | dang_multitenant_core_v1 |
| 20261126150631 | dang_rls_hardening_and_fk_delete_scope |
| 20261126150925 | dang_rls_tenant_scoping_and_rag_v1 |
| 20261126151030 | dang_rls_policy_performance_and_fk_indexes |

The inspected public schema contains 14 application tables:

1. profiles
2. user_settings
3. conversations
4. messages
5. organizations
6. organization_members
7. departments
8. agents
9. workflow_registry
10. tool_registry
11. agent_runs
12. audit_events
13. knowledge_documents
14. knowledge_chunks

RLS was enabled on all 14 tables. The live catalog also confirmed the organization/member role model, tenant-scoped composite foreign keys, profile creation trigger, updated-at triggers, authorization helper functions, RAG search function, and supporting indexes. knowledge_chunks.embedding is extensions.vector(1024).

## Owner-approved reconstruction decision — 2026-12-07

The original historical SQL bodies were absent from the GitHub branch and were not stored in the migration ledger. The project owner explicitly instructed that all seven missing files be rebuilt from scratch using the accessible DANG project as the schema reference.

Accordingly, the seven files now exist in supabase/migrations/ with their recorded version/name pairs. Each file begins with the marker DANG BASELINE RECONSTRUCTION. Their contents are reconstructed from the live catalog, not represented as the original historical SQL byte stream.

The reconstruction is split into the seven recorded phases:

1. Private schema and internal namespace privileges
2. User profile/settings and conversation foundation, extensions, and foundational indexes
3. Auth user-to-profile trigger
4. Multi-tenant core tables and update triggers
5. Tenant-safe composite foreign keys and immutable membership identity
6. Tenant authorization helpers, RLS policies, organization creation, and RAG search
7. RLS/FK performance indexes

## Verification gate

A separate baseline-replay GitHub Actions job now:

1. Creates a disposable PostgreSQL 17 database with minimal Supabase Auth primitives.
2. Replays all seven reconstructed baseline SQL files in timestamp order.
3. Checks the 14 tables, RLS coverage, policy inventory, vector dimension, triggers, composite foreign keys, HNSW index, profile auto-creation, tenant isolation, role checks, and organization creation RPC.

docs/database/baseline-migrations.json records source_provenance=reconstructed_from_live_schema and replay_verified=true after the clean replay passed. The strict baseline checker now accepts the seven-file source baseline. Verification evidence: commit 18cc359d225073bc72f6ad46dc3dc2710ad15c9b; Python Quality push run 5661 (ID 47699836721) succeeded; baseline-replay job also succeeded on PR run 5662 (ID 47699841385).

## Critical safety boundary

**Do not apply these seven reconstructed files to the existing canonical DANG project.** The seven versions are already recorded in its migration ledger. Reapplying them would attempt to recreate existing objects and could damage the live database.

The reconstruction is intended for clean-install replay and future environment rebuilds. It does not alter the canonical Supabase schema or data. It also does not prove that the later feature migrations have all been replayed against this complete baseline; that remains a separate verification step.

## Post-baseline cleanup migration — 2026-12-07

The seven reconstructed baseline versions remain the canonical baseline and were not rewritten. One additional forward-only cleanup migration, version `20261207071014`, was applied to the live DANG project. It removes an unused legacy provider column from `public.workflow_registry`.

Read-only preflight confirmed the table contained zero rows and no dependent constraints, indexes, views, triggers, or functions referenced the column. Postflight inspection confirmed the legacy column is absent. The disposable baseline CI job seeds a synthetic copy of the old column, applies the cleanup migration, and asserts that the column is removed.

The cleanup migration is separate from the seven-file baseline manifest. Do not replay the seven reconstructed baseline migrations against the live project.
