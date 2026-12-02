# Phase 211 — Authoritative Baseline SQL Source Recovery Audit

Date: 2026-12-01  
Repository: `ata205080-design/dang-core`  
Branch: `feature/backend-architecture-alignment`  
Starting head: `fe12469841ee194f52cc72a38504ea4d4fc5c7bf`

## Objective

Recover the seven applied canonical baseline migration source files byte-for-byte from an authoritative repository history, branch, pull request, Library/workspace artifact, or trusted backup. Reconstructed SQL, schema snapshots, generated candidates, and similarly named migrations are not acceptable substitutes.

## Outcome

**Blocked — no authoritative copy of any of the seven exact files was recovered.**

The seven missing sources are:

1. `20261116100312_dang_initial_private_schema.sql`
2. `20261116100324_dang_security_and_fk_index_hardening.sql`
3. `20261116185828_dang_auto_create_profile_on_signup.sql`
4. `20261126150525_dang_multitenant_core_v1.sql`
5. `20261126150631_dang_rls_hardening_and_fk_delete_scope.sql`
6. `20261126150925_dang_rls_tenant_scoping_and_rag_v1.sql`
7. `20261126151030_dang_rls_policy_performance_and_fk_indexes.sql`

## Evidence and search scope

- Queried GitHub code search for each exact filename; no matching source result was returned.
- Queried the GitHub commit history endpoint for each exact path under `supabase/migrations/`; all seven returned zero commits.
- Inspected recursive repository trees for the principal candidate branches: `main`, `feature/dang-core-google-audio-integration`, `feature/google-rag-ingestion-completion`, and `integration/dang-backend-safe-consolidation-2026-11-29`; none contained the seven files.
- Inspected PR diffs for PRs #1–#6; none contained the exact missing migration paths.
- Searched the connected conversation/Library file corpus for the exact filenames and migration identifiers; no exact authoritative source was returned.
- A similarly named older artifact, `dang_migration_002_security_hardening(1).sql`, was surfaced in Library search. It is not one of the seven timestamped sources and does not establish historical identity, ordering, schema equivalence, or byte-for-byte provenance. It is explicitly excluded from recovery.

This is a bounded search of the named repository branches, PRs, exact paths, and connected Library search results. It does not prove that no copy exists in an offline developer workstation, private backup, or unindexed archive.

## Current migration inventory

The latest strict baseline-checker output on the preceding CI revision reported:

- 47 tracked SQL migration sources with valid, unique 14-digit timestamps.
- Seven applied canonical baseline source files still missing.
- Strict baseline gate remains blocked.

The count of 47 refers to currently tracked SQL source files, not a complete historical migration chain. The seven missing files must not be inferred or recreated from that count.

## Safety decision

- Do not reconstruct or approximate the missing SQL.
- Do not rename or repurpose the unrelated Library migration artifact.
- Do not change the canonical Supabase project `xxcofgrqofonjqrckkze`.
- Do not apply migrations, alter the migration ledger, or perform schema/data writes on the canonical database.
- Keep AgentCore disconnected from Durable Run until the authoritative baseline is recovered and the complete ordered PostgreSQL 17 migration/test gate is green.
- Keep PR #7 open, Draft, unmerged, and based on `feature/dang-core-google-audio-integration`.

## Required input to unblock

The exact seven files must be exported from the original trusted developer workspace or authoritative backup, preserving their original bytes and filenames. After receipt:

1. Compute SHA-256 for each supplied file.
2. Compare the exact content and filename against the expected migration inventory.
3. Review dependencies and timestamp ordering against the complete migration chain.
4. Run the strict baseline checker and disposable PostgreSQL 17 replay/contracts.
5. Only after all gates pass, proceed to the separately scoped identity-erasure implementation.

Until those steps pass, the identity-erasure implementation and any production migration remain blocked.
