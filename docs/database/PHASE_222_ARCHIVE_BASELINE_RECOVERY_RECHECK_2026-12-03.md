# Phase 222 — Baseline Archive Recovery Recheck (2026-12-03)

Status: **BLOCKED — no authoritative baseline DDL recovered**
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Reviewed branch head at recheck: `1c8befbaa214210d1267b1248224209217c1f5a4`

## Safety boundary

- No live Supabase project was connected to or queried.
- No database DDL, data mutation, migration replay, deploy, or Billing activation was performed.
- No file was copied into `supabase/migrations/`.
- No placeholder or empty historical migration was created.
- The independent baseline remains separate from timestamped feature migrations.

## Recovery sources checked

The Library archives available for this project were materialized and inspected as ZIP archives:

| Archive | Size | SQL/migration files found |
|---|---:|---:|
| `dang-core-feature-backend-architecture-alignment (1).zip` | 926,621 bytes | Active feature migration set only; no seven historical baseline SQL files |
| `dang (2)(3).zip` | 2,716,523 bytes | 0 |
| `dang (2)(2).zip` | 5,338,317 bytes | 0 |
| `dang (2)(1).zip` | 5,338,317 bytes | 0 |
| `dang (2).zip` | 4,827,767 bytes | 0 |

A Library search for the seven exact historical migration filenames also did not return a matching SQL source:

- `20261116100312_dang_initial_private_schema`
- `20261116100324_dang_security_and_fk_index_hardening`
- `20261116185828_dang_auto_create_profile_on_signup`
- `20261126150525_dang_multitenant_core_v1`
- `20261126150631_dang_rls_hardening_and_fk_delete_scope`
- `20261126150925_dang_rls_tenant_scoping_and_rag_v1`
- `20261126151030_dang_rls_policy_performance_and_fk_indexes`

This is a bounded recovery search of the currently available Library files, not proof that no external backup exists.

## Similar-looking SQL rejected as a source

The Library contains `001_DANG_CORE_SCHEMA_REVIEWED.sql`, but it is explicitly a reviewed draft, not executed. It targets a different `dang.*` schema and a Neon-oriented PostgreSQL 15+ design, whereas this repository's current migration chain and adapters target the Supabase `public` schema. It is not an authoritative source for the missing DANG Core baseline and must not be copied into this repository.

The Library also contains `DANG_POSTGRES17_BASELINE_BUILD_PACKAGE.md`. It is explicitly draft/non-executable and says not to create executable baseline SQL until relation contracts, Auth/Storage prerequisites, role/grant ownership, RLS, and target isolation are independently verified.

## Verified current feature chain

At the reviewed branch head, the repository contains 53 active timestamped feature SQL migrations and 30 SQL contract test files. The CI coverage guard now checks that every one of these files is referenced by at least one GitHub Actions workflow. This is workflow coverage, not proof that a complete clean-install baseline exists.

## Remaining blockers before baseline generation

1. Recover authoritative DDL or a trusted schema-only backup for the seven historical baseline migrations.
2. Reconcile all 14 documented core relations with the active feature migration dependencies and current Python adapter contracts.
3. Verify Supabase Auth and Storage prerequisites in a disposable Supabase-compatible PostgreSQL 17 environment.
4. Verify exact function owners, effective grants, RLS policies, role memberships, and `BYPASSRLS`.
5. Resolve the Firebase UID TEXT identity contract against the existing UUID-based feature migration assumptions without silently mapping identities.
6. Implement and review the fail-closed baseline runner only after the above contracts are resolved.
7. Execute fresh install, ordered feature replay, tenant-isolation tests, privilege tests, and catalog fingerprinting in disposable CI.

## Exit decision

**Do not generate or apply baseline SQL yet.** The safe next action is to finish the relation/column/constraint dependency matrix and obtain an authoritative schema source. If no authoritative source can be recovered, record the missing contract explicitly and require an approved architecture decision before generating DDL.
