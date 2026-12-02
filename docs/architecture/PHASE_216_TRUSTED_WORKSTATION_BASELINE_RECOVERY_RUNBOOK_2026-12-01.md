# Phase 216 — Trusted Workstation Recovery Runbook for Seven Baseline Migrations

Date: 2026-12-01  
Repository: `ata205080-design/dang-core`  
Branch: `feature/backend-architecture-alignment`  
Parent: `36255ebafa4790e25a0dd65b35508a281dd1cec9`  
Scope: documented, read-only recovery procedure for the original seven SQL migration files. No repository/database changes.

## Purpose

Phases 211 and 215 did not find the seven exact files in the currently advertised GitHub branch snapshots or searchable commit history. The remaining plausible source is the original trusted developer workstation, including local-only branches, reflogs, unreachable Git objects, backups, or CI artifacts.

This runbook deliberately avoids rewriting Git history, changing the active branch, cleaning the worktree, running migrations, or modifying the canonical Supabase project.

## Required filenames

```text
20261116100312_dang_initial_private_schema.sql
20261116100324_dang_security_and_fk_index_hardening.sql
20261116185828_dang_auto_create_profile_on_signup.sql
20261126150525_dang_multitenant_core_v1.sql
20261126150631_dang_rls_hardening_and_fk_delete_scope.sql
20261126150925_dang_rls_tenant_scoping_and_rag_v1.sql
20261126151030_dang_rls_policy_performance_and_fk_indexes.sql
```

## 1. Preserve the workstation state

- Do not run `git gc`, `git prune`, `git clean`, `git reset --hard`, or reclone over the original directory.
- Do not switch branches or run a pull/rebase before taking a copy.
- Make a filesystem copy of the complete repository directory, including the hidden `.git` directory, to a separate recovery location.
- Work only on that copy for forensic inspection.

## 2. Inspect local refs and history

Run from the copied repository directory in PowerShell:

```powershell
git status --short --branch
git branch --all --verbose --no-abbrev
git tag --list
git log --all --full-history --name-status -- supabase/migrations
```

Search exact paths across all refs:

```powershell
$names = @(
  "20261116100312_dang_initial_private_schema.sql",
  "20261116100324_dang_security_and_fk_index_hardening.sql",
  "20261116185828_dang_auto_create_profile_on_signup.sql",
  "20261126150525_dang_multitenant_core_v1.sql",
  "20261126150631_dang_rls_hardening_and_fk_delete_scope.sql",
  "20261126150925_dang_rls_tenant_scoping_and_rag_v1.sql",
  "20261126151030_dang_rls_policy_performance_and_fk_indexes.sql"
)
foreach ($name in $names) {
  git log --all --full-history --format="%H %ad %s" --date=iso -- "supabase/migrations/$name"
}
```

Also inspect local reflogs without expiring them:

```powershell
git reflog show --all --date=iso
```

## 3. Inspect unreachable objects without changing the repository

Use read-only object enumeration:

```powershell
git fsck --full --no-reflogs --unreachable
```

Do not use `--lost-found` on the original repository. For each reported unreachable commit, inspect its tree:

```powershell
git ls-tree -r --name-only <COMMIT_SHA> -- supabase/migrations
```

For any matching blob/path discovered in a commit, extract it to a separate recovery folder:

```powershell
New-Item -ItemType Directory -Force .\baseline-recovery | Out-Null
git show <COMMIT_SHA>:supabase/migrations/<EXACT_FILENAME> |
  Set-Content -Encoding utf8 .\baseline-recovery\<EXACT_FILENAME>
```

Important: PowerShell text pipelines can alter encoding or line endings. Prefer byte-preserving extraction with Git's object plumbing or a binary-safe script. After extraction, compare hashes against a second independent extraction before treating the file as byte-exact. Do not regard a pipeline-generated file as byte-exact without verification.

## 4. Search backups and artifacts

Search trusted locations for the exact filenames, not approximate names:
- workstation backup snapshots;
- archived ZIP/TAR repository copies;
- original development workspace exports;
- CI artifacts from the migration-authoring runs;
- private Git remotes or unpushed clones known to belong to the project.

Do not use a similarly named SQL file, a schema dump, the live database schema, or a reconstructed migration as a substitute.

## 5. Byte-preserving validation

Once candidate originals are found, place copies in a separate folder and calculate SHA-256:

```powershell
Get-FileHash .\baseline-recovery\*.sql -Algorithm SHA256 |
  Format-Table Path, Hash -AutoSize
```

Verify:
- all seven exact filenames are present;
- file sizes are non-zero;
- hashes are stable across two independent copies;
- line endings and encoding are preserved;
- provenance identifies the original repository/backup and commit or archive;
- no file was regenerated, normalized, reformatted, or edited.

A SHA-256 hash proves byte identity between copies, not historical provenance by itself. Provenance must be documented separately.

## 6. Handoff

Supply the seven original files as an archive or individual attachments. Do not apply them to any database.

After receipt, the project workflow will:
1. record file hashes and provenance;
2. compare exact filenames and migration timestamps;
3. verify the complete migration inventory and dependency order;
4. run the strict baseline checker;
5. replay the full migration chain on disposable PostgreSQL 17;
6. run RLS, grants, FK, Durable Run, and application contract tests;
7. review all failures before considering any implementation gate.

## Safety boundary

- No production/canonical Supabase project is accessed or changed.
- No migration is applied or reconstructed.
- No Git history rewrite, garbage collection, pruning, or destructive cleanup is authorized.
- PR #7 remains open, Draft, unmerged, and on its existing base branch.
- AgentCore remains disconnected from Durable Run until its separate gates pass.
- Account-deletion worker remains disabled.

## Next phase

**Phase 217 — Verify recovered source bytes, provenance, migration ordering, and disposable PostgreSQL 17 replay.** This phase can begin only after the seven original files are supplied.
