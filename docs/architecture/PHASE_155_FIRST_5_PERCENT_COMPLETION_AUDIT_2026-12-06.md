# Phase 155 — First 5% Completion Audit and Safe Gate Report

Date: 2026-12-06

## Scope

This phase closes the repository/CI audit portion of the first 5% work package and records the exact external prerequisites preventing a safe database-baseline pass. It does not claim that missing SQL sources were recovered or that the database gate passed.

## Verified repository state

- Repository: `ata205080-design/dang-core`
- Working branch: `feat/agent-harness-completion`
- Audited branch HEAD before this report: `59c4b335101ac938c7315f57d313065105146705`
- PR #32 remains open and Draft; no merge was performed.
- Previously reported successful CI runs on the prior code commit are historical evidence only and must not be represented as CI for this report's commit until new runs complete.

## Canonical migration manifest

The branch contains `docs/database/baseline-migrations.json`, blob SHA `39da2f6a4635102f6574e8b9409bec4b84581631`. It declares project_ref `xxcofgrqofonjqrckkze` and lists these seven applied baseline source names:

1. `20261116100312_dang_initial_private_schema.sql`
2. `20261116100324_dang_security_and_fk_index_hardening.sql`
3. `20261116185828_dang_auto_create_profile_on_signup.sql`
4. `20261126150525_dang_multitenant_core_v1.sql`
5. `20261126150631_dang_rls_hardening_and_fk_delete_scope.sql`
6. `20261126150925_dang_rls_tenant_scoping_and_rag_v1.sql`
7. `20261126151030_dang_rls_policy_performance_and_fk_indexes.sql`

The user's designated primary Supabase project is `iljeopryjyrngdyzifgz`. The manifest project_ref mismatch is unresolved. Do not silently rewrite the manifest or infer that the listed migrations belong to the primary project.

## Provenance search completed

The existing Phase 72 report at `docs/architecture/PHASE_72_LIBRARY_SQL_ARCHIVE_PROVENANCE_AUDIT_2026-11-29.md` records that historical Library SQL candidates are drafts for a distinct `dang.*` schema/database generation and are not authoritative copies of these seven `public`-schema baseline migrations.

A further repository search checked the named migration sources against the available refs:
- `main`
- `feat/agent-harness-completion`
- `feature/operation-ledger-outbox`
- `integration/dang-backend-safe-consolidation-2026-11-29`
- `audit/supabase-gateway-readiness-2026-11-28`

No exact source file was found on those refs. Exact-name GitHub code/commit searches did not identify an authoritative recovery commit. The repository's available Actions artifact listing did not provide a usable source archive.

## Access limitation

A read request to Supabase project `iljeopryjyrngdyzifgz` returned a permission error. Consequently, this phase did not inspect the live migration ledger, schema catalog, or database backup inventory. No claim is made that the remote database has been fully audited.

## Safety decisions

- No migration SQL was invented, copied from unrelated drafts, renamed, or applied.
- No Supabase project, schema, migration history, secret, credential, or production setting was changed.
- No PR merge, deployment, worker activation, or scheduler activation was performed.
- The historical CI successes are not carried forward as proof for this documentation commit.

## Acceptance status

| Check | Status |
|---|---|
| Repository branch and PR state recorded | PASS |
| Existing CI evidence distinguished from current commit | PASS |
| Seven canonical migration names recorded | PASS |
| Available refs and repository history searched | PASS |
| Historical SQL drafts rejected as non-authoritative | PASS |
| Manifest project_ref reconciled with primary project | BLOCKED |
| Live Supabase migration ledger inspected | BLOCKED — connector permission denied |
| Exact original bytes/provenance recovered for all seven files | BLOCKED |
| Disposable database replay of canonical baseline completed | BLOCKED |

## Revalidation on 2026-12-06 — Commit 67922327785d5ef5f331fdb77dd749c9eeb8c0c3

The repository/CI portion was rechecked after the follow-up hardening commits.

- Current branch HEAD at revalidation: `67922327785d5ef5f331fdb77dd749c9eeb8c0c3`.
- Python Quality run #5617 completed successfully: 66/66 steps; no failed steps.
- Squid Egress Proxy Runtime run #2946 completed successfully: 12/12 steps; no failed steps.
- The PR remains open, Draft, and unmerged.
- GitHub commit history was queried by each of the seven exact migration paths under `supabase/migrations/`; all seven returned zero commits. This adds path-history evidence that the files were not merely deleted from the currently inspected refs.
- The seven migration source bodies remain unavailable in the accessible repository history.
- A fresh read-only request to the designated Supabase project `iljeopryjyrngdyzifgz` again returned connector permission denied. The live migration ledger and schema therefore remain unverified.

These CI results verify the repository's existing tests and disposable feature-migration chain. They do **not** establish recovery of the seven baseline SQL files, reconcile the manifest's `project_ref`, or prove the canonical Supabase migration ledger.

## Baseline target guard hardening — Commit 08760eb33fb1ab8752741f880814b93b1b77a7d8

To prevent a future source-recovery bundle from being silently attributed to the wrong Supabase project:

- `migration_baseline.py` now accepts `--expected-project-ref` and compares it with the manifest's declared `project_ref`.
- The Python Quality workflow supplies the designated primary project ref `iljeopryjyrngdyzifgz` to the baseline report step.
- Unit tests cover strict rejection and non-strict diagnostic reporting when the manifest points at another project.
- The report-only CI step remains non-strict so ordinary code-quality tests can complete; a strict baseline invocation still exits non-zero while the mismatch or missing source bodies remain unresolved.

Validation for commit `08760eb33fb1ab8752741f880814b93b1b77a7d8`:
- Python Quality push run #5624: success, 66/66 steps.
- Squid Egress Proxy Runtime run #2954: success, 12/12 steps.

This is a guardrail improvement, not a database-baseline pass. The manifest still declares `xxcofgrqofonjqrckkze`, the seven original SQL bodies remain absent from accessible repository history, and Supabase read access remains denied. The strict 5% database gate therefore remains BLOCKED.

## Exit condition for the database-baseline gate

The database-baseline gate can pass only after both are established:
1. The manifest's project_ref is authoritatively reconciled with the intended Supabase project and its migration ledger.
2. Exact original migration sources (or an independently verifiable canonical source bundle) are recovered and replay successfully in a disposable database.

Until then, the first 5% work package is **partially completed, not fully passed**. Independent work on Agent Harness and other repository-only areas may continue without waiting for this database gate.


## Owner-directed reconstruction update — 2026-12-07

The previous blocked conclusion is superseded for the DANG baseline source-reconstruction task.

### Correct Supabase target

The earlier report incorrectly treated iljeopryjyrngdyzifgz as the DANG project. A fresh Supabase project listing identifies the actual project named DANG as xxcofgrqofonjqrckkze (PostgreSQL 17.11, ACTIVE_HEALTHY). iljeopryjyrngdyzifgz is a separate project and must not be used as the DANG baseline target.

The DANG project's live migration ledger confirms all seven baseline versions listed above. Read-only catalog inspection confirmed 14 public application tables, RLS enabled on all 14, tenant-role helpers, auth profile trigger, update triggers, tenant-safe composite foreign keys, RAG search RPC, and the supporting indexes. knowledge_chunks.embedding is extensions.vector(1024).

### Seven source files reconstructed

At the owner's explicit direction, all seven missing files were rebuilt from scratch and committed under their recorded version/name pairs in supabase/migrations. Each begins with the marker DANG BASELINE RECONSTRUCTION. They are schema-derived clean-install reconstructions from the canonical live catalog; they are not claimed to be the original historical SQL byte stream.

Additional verification assets:
- tests/sql/bootstrap_supabase_platform.sql
- tests/sql/assert_reconstructed_baseline.sql
- A dedicated baseline-replay GitHub Actions job that creates a disposable PostgreSQL 17 database, replays all seven SQL files in timestamp order, and checks schema inventory, RLS, policies, vector dimension, triggers, composite foreign keys, profile creation, tenant isolation, role checks, and organization creation RPC.

### Replay evidence

The seven-file replay and assertions passed on commit 18cc359d225073bc72f6ad46dc3dc2710ad15c9b:
- Python Quality push run #5661 (ID 47699836721): success.
- Baseline-replay job on Python Quality PR run #5662 (ID 47699841385): success.
- Squid Egress Proxy Runtime PR run #2991 (ID 47699841228): success.

The manifest now records source_provenance=reconstructed_from_live_schema and replay_verified=true. The CI baseline check uses the correct DANG project ref xxcofgrqofonjqrckkze and strict mode.

### Safety boundary and current status

- No migration was applied to the canonical DANG database; its seven versions were already recorded there.
- No production schema/data, credentials, secrets, workers, or schedulers were changed.
- PR #32 remains open and Draft; it has not been merged.
- The seven-file clean-install baseline reconstruction is complete and replay-verified. This does not claim that later feature migrations or the full Agent Harness are complete.

## Follow-up — 2026-12-07

A subsequent read-only audit confirmed the canonical DANG project and its seven applied baseline versions. A separate forward-only cleanup migration, version `20261207071014`, was then applied to remove the unused legacy provider column from `public.workflow_registry`. Preflight showed zero rows and no dependent objects; postflight confirmed the column is absent.

This is the only production database migration applied in this cleanup task. The seven reconstructed baseline source files and their manifest were not changed. The cleanup migration is independently replay-tested in CI.
