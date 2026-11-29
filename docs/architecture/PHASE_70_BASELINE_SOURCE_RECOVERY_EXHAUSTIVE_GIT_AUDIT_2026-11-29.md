# Phase 70 — Canonical Baseline Source Recovery: Exhaustive Git Audit

Date: 2026-11-29

## Objective

Continue the canonical migration-source recovery without reconstructing, synthesizing, or applying database SQL. The seven baseline migrations are recorded as applied in the canonical DANG project, but their exact source bodies are missing from the previously inspected feature branch.

## Search performed

Read-only GitHub inspection covered:

- All 11 branches returned by the repository branch listing:
  - `audit/idempotency-implementation-gap`
  - `audit/supabase-gateway-readiness-2026-11-28`
  - `feat/idempotency-actor-fingerprint`
  - `feat/idempotency-state-machine-design`
  - `feat/operation-ledger-outbox`
  - `feat/operation-ledger-outbox-clean`
  - `feature/google-rag-ingestion-completion`
  - `feature/operation-ledger-outbox`
  - `feature/tool-execution-core`
  - `fix/gateway-idempotency-replay-guard`
  - `main`
- Recursive Git tree listings for each of those branch heads.
- Repository releases endpoint: no releases were returned.
- Repository code search for the exact initial baseline migration filenames and key schema identifier `approval_execution_payloads`.

## Result

None of the seven exact baseline migration filenames was present in any of the 11 inspected branch trees:

1. `20261116100312_dang_initial_private_schema.sql`
2. `20261116100324_dang_security_and_fk_index_hardening.sql`
3. `20261116185828_dang_auto_create_profile_on_signup.sql`
4. `20261126150525_dang_multitenant_core_v1.sql`
5. `20261126150631_dang_rls_hardening_and_fk_delete_scope.sql`
6. `20261126150925_dang_rls_tenant_scoping_and_rag_v1.sql`
7. `20261126151030_dang_rls_policy_performance_and_fk_indexes.sql`

The branches contain later feature migrations, and several contain a catalog snapshot and a generated candidate SQL file. Those artifacts do not contain or prove the exact original SQL bodies. The `supabase/tests/baseline_bootstrap.sql` file is a disposable CI compatibility shim that creates only minimal roles and `auth.uid()`; it is not a production schema baseline.

The `main` branch tree did not contain the migration or baseline paths. No GitHub releases were available as an alternate source.

## Recovery conclusion

The exact seven source files are not recoverable from the currently visible branches, tags/release artifacts, or indexed code search in this repository. This does not prove that no external backup or developer workstation copy exists.

Authoritative recovery must now come from one of:

1. The original developer workstation's Git object database, reflogs, local branches, stashes, or filesystem backup.
2. A verified repository clone/bundle from before the files were lost.
3. A trusted CI artifact or release archive that contains the exact migration files.
4. A verified backup/export that preserves the original SQL bodies and can be tied to the recorded migration versions.

A live schema dump may help validate recovered source, but it is not a substitute for the historical migration bodies.

## Required evidence for each recovered file

- Exact filename and version prefix.
- Original SQL bytes, not reconstructed SQL.
- Provenance (repository commit, bundle, backup artifact, or trusted archive).
- SHA-256 checksum recorded before adding it to the safe branch.
- Review against the canonical migration ledger and relevant schema objects.
- Successful ordered replay on a disposable PostgreSQL/Supabase environment.

## Safety boundary

- No database query or mutation was performed in this phase.
- No migration was generated or applied.
- No canonical Supabase project, n8n workflow, Cloudflare/Neon setting, payment configuration, secret, or production deployment was changed.
- No branch other than `integration/dang-backend-safe-consolidation-2026-11-29` was modified.
- This is an evidence audit only; it is not a verified or frozen database release.

## Gate

**Blocked pending authoritative source recovery.** Do not use `generated-candidate-2026-11-28.sql` or `baseline_bootstrap.sql` as replacements. Do not run `db pull`, migration repair, or `db push` to manufacture historical provenance.

## Deleted-path history check

A second read-only check queried GitHub commit history by the exact `supabase/migrations/<filename>` path for each of the seven baseline files. All seven queries returned zero commits. Thus, the currently accessible GitHub commit history does not expose a deletion commit or historical blob at those exact paths.

This check is scoped to the exact expected paths; it cannot rule out a copy under a different filename or in an external repository, local clone, bundle, or backup.
