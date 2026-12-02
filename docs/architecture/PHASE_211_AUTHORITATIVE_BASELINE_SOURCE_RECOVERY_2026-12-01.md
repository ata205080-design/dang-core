# Phase 211 — Authoritative Baseline Source Recovery and CI Revalidation

Date: 2026-12-01
Repository: `ata205080-design/dang-core`
Working branch: `feature/backend-architecture-alignment`
Starting head: `fe12469841ee194f52cc72a38504ea4d4fc5c7bf`

## Objective

Recover the seven applied historical baseline SQL migration sources from authoritative repository history or an available verified backup. Do not reconstruct them from schema snapshots, current database state, migration names, or later feature migrations.

## CI revalidation on the starting head

The automatically triggered workflows for commit `fe12469841ee194f52cc72a38504ea4d4fc5c7bf` completed successfully:

- Python Quality #4003 — success.
- Durable Run PostgreSQL Contract #300 — success.
- Squid Egress Proxy Runtime #1459 — success.

The Python Quality job completed its account-deletion SQL checks, including organization and Storage preflight, concrete resource adapters, approval and operation identity redaction, identity foreign-key remediation, active-execution preflight, and the canonical baseline source-status check.

The active-execution fixture was corrected in the preceding commit to acquire a fenced run lease with `claim_agent_run` before recording a running step. The test now follows the production lease contract rather than bypassing it.

These are GitHub-hosted CI results against disposable test infrastructure. They do not establish canonical Supabase equivalence or authorize a production migration.

## Recovery searches performed

Checked all currently enumerated repository branches and their recursive Git trees, exact-path commit history queries for each of the seven migration filenames, available earlier pull requests and their file diffs, and the tracked migration inventory at the working head. No exact original copy of any of the seven missing files was located in those sources.

A semantic search of the connected Library was also attempted for the exact filenames and historical baseline terms. It returned unrelated DANG materials and did not surface a verified SQL source. This is not proof that no copy exists in a user's local developer workspace or offline backup.

## Missing authoritative sources

1. `20261116100312_dang_initial_private_schema.sql`
2. `20261116100324_dang_security_and_fk_index_hardening.sql`
3. `20261116185828_dang_auto_create_profile_on_signup.sql`
4. `20261126150525_dang_multitenant_core_v1.sql`
5. `20261126150631_dang_rls_hardening_and_fk_delete_scope.sql`
6. `20261126150925_dang_rls_tenant_scoping_and_rag_v1.sql`
7. `20261126151030_dang_rls_policy_performance_and_fk_indexes.sql`

At this head, the strict migration-baseline checker reported 47 tracked SQL migration sources with valid unique timestamps and blocked on these seven applied canonical baseline sources. The required complete source set is therefore 54 files.

## Gate decision

**Phase 211 recovery gate: BLOCKED — authoritative source files not recovered.**

Do not synthesize or reverse-engineer replacements for these historical files; apply feature migrations to canonical Supabase project `xxcofgrqofonjqrckkze`; run production DDL or change the migration ledger; implement Phase 210 identity-erasure migration/resource adapters that depend on the missing original schema and constraints; or enable account-deletion execution or its worker.

Next required input: the exact seven SQL files from the trusted original developer workspace or an authoritative backup. Once supplied, compare byte-level hashes, verify filenames and timestamp order, and inspect original constraints/FKs before proceeding.

## PR and environment safety

PR #7 remains open, Draft, and unmerged. Its base remains `feature/dang-core-google-audio-integration`. No production database operation, deployment, external credential activation, worker activation, or merge was performed in this phase.
