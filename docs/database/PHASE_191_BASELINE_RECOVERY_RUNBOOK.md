# Phase 191 — Baseline SQL Recovery Runbook

Date: 2026-12-01
Status: operator-assisted recovery required; no source files recovered by this runbook yet.

## Objective

Recover the seven original canonical baseline SQL files byte-for-byte. This procedure is inventory and verification only. It does not reconstruct SQL, change the migration ledger, or contact the production database.

## Exact required filenames

```text
20261116100312_dang_initial_private_schema.sql
20261116100324_dang_security_and_fk_index_hardening.sql
20261116185828_dang_auto_create_profile_on_signup.sql
20261126150525_dang_multitenant_core_v1.sql
20261126150631_dang_rls_hardening_and_fk_delete_scope.sql
20261126150925_dang_rls_tenant_scoping_and_rag_v1.sql
20261126151030_dang_rls_policy_performance_and_fk_indexes.sql
```

## 1. Search the original Windows workspace

Open PowerShell on the original development computer. Set `$roots` only to folders you own and intend to search. Include the old repository folder, extracted ZIP/backup folders, and any local Git clone.

```powershell
$names = @(
  '20261116100312_dang_initial_private_schema.sql',
  '20261116100324_dang_security_and_fk_index_hardening.sql',
  '20261116185828_dang_auto_create_profile_on_signup.sql',
  '20261126150525_dang_multitenant_core_v1.sql',
  '20261126150631_dang_rls_hardening_and_fk_delete_scope.sql',
  '20261126150925_dang_rls_tenant_scoping_and_rag_v1.sql',
  '20261126151030_dang_rls_policy_performance_and_fk_indexes.sql'
)
$roots = @(
  "$env:USERPROFILE\Documents\GitHub",
  "$env:USERPROFILE\Downloads",
  "$env:USERPROFILE\Desktop"
)
Get-ChildItem -Path $roots -File -Recurse -ErrorAction SilentlyContinue |
  Where-Object { $names -contains $_.Name } |
  Select-Object FullName, Length, LastWriteTime
```

If the original repository is elsewhere, add its exact path to `$roots`. Do not search unrelated system directories or cloud accounts without authorization.

## 2. Inspect local Git history and unreachable objects

From the original repository folder:

```powershell
git status --short
git branch -a
git log --all --name-status -- '*20261116100312*' '*20261116100324*' '*20261116185828*' '*20261126150525*' '*20261126150631*' '*20261126150925*' '*20261126151030*'
git fsck --full --no-reflogs --unreachable
```

If `git fsck` reports unreachable commits or blobs, inspect them read-only. Do not run `git gc`, `git prune`, reset, clean, or rewrite refs before preserving a copy of the repository. A blob is a candidate only after its path, provenance, and contents are established.

## 3. Check backups and archives

Check only known project backups, ZIP archives, external drives, or backup snapshots. Extract candidate archives to a separate temporary folder; do not overwrite the current working tree. Search for the exact filenames above.

A screenshot, schema dump, migration ledger row, generated diff, or current database schema is not an authoritative substitute for original SQL source.

## 4. Verify recovered candidates

Copy candidates into a separate recovery folder while preserving their exact names. Record SHA-256 hashes and file sizes:

```powershell
Get-ChildItem .\recovered-baseline -File |
  Sort-Object Name |
  Get-FileHash -Algorithm SHA256 |
  Format-Table Path, Hash
Get-ChildItem .\recovered-baseline -File |
  Sort-Object Name |
  Select-Object Name, Length, LastWriteTime
```

For each file, record where it came from (repository commit/blob, backup name and date, or original workspace path). A matching filename alone is insufficient. Prefer an original Git blob or a verified backup with a clear chain of custody.

Do not edit line endings, formatting, comments, SQL, or timestamps during recovery. If multiple candidate versions exist, preserve all candidates and compare provenance; do not choose one by guessing.

## 5. Important limitation of the automated strict gate

The current `scripts/check_migration_baseline.py --strict` check verifies migration filename inventory, manifest consistency, non-empty files, and rejects a small set of explicitly marked reconstructed-candidate headers. It does **not** prove byte-for-byte historical authenticity, Git provenance, or equivalence to the original applied SQL. A fabricated non-empty file without those marker strings could satisfy the current presence check. Therefore, a green strict gate is necessary but not sufficient evidence of successful recovery. Human provenance review and comparison against an authoritative original/backup are mandatory.

## 6. Handoff and repository gate

Once all seven original files are recovered and provenance is recorded:

1. Provide the seven files and their SHA-256 hashes for review.
2. Confirm they match the canonical project migration history and expected filenames.
3. Add the originals to a dedicated recovery branch/commit only after review.
4. Run `python scripts/check_migration_baseline.py --strict`.
5. Replay the complete migration chain on a disposable PostgreSQL 17 database and run all migration/contract tests.
6. Reconcile any mismatch before considering a staging rollout.

The strict gate and disposable replay are not authorization to migrate the canonical Supabase project.

## 7. Stop conditions

Stop and report blocked if any file is missing, provenance is unclear, multiple candidates conflict, hashes change unexpectedly, or the strict baseline gate fails. Never synthesize SQL from live schema, never create empty placeholders, and never run a production migration as part of recovery.

## 8. Current outcome

This document provides a reproducible recovery procedure. It does not claim that any baseline file has been found or restored. Phase 191 remains blocked until the seven exact original files are supplied and verified.
