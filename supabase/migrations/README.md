# Supabase Migrations

Migration files in this directory are ordered by their 14-digit timestamp prefix.

## Canonical DANG baseline

The canonical DANG Supabase project is xxcofgrqofonjqrckkze. Its migration ledger records seven applied baseline versions. The original historical SQL bodies were not present in the repository. On 2026-12-07, the seven source files were reconstructed from a read-only inspection of the canonical DANG catalog.

These seven files are explicitly marked DANG BASELINE RECONSTRUCTION. They represent a clean-install reconstruction of the observed schema, constraints, indexes, functions, triggers, grants, and RLS policies. They are not claimed to be byte-for-byte copies of the original historical SQL.

The reconstruction covers the 14 observed public application tables. knowledge_chunks.embedding is extensions.vector(1024). All 14 tables had RLS enabled in the inspected canonical database.

## Verification and safety

- tests/sql/bootstrap_supabase_platform.sql creates only the minimum Supabase Auth roles/schema needed for a disposable PostgreSQL replay.
- The baseline-replay GitHub Actions job replays all seven reconstructed baseline files in timestamp order and runs schema/RLS/tenant-isolation assertions.
- docs/database/baseline-migrations.json records provenance and clean-replay verification. The seven-file clean replay passed on commit 18cc359d225073bc72f6ad46dc3dc2710ad15c9b.
- Run python scripts/check_migration_baseline.py --strict --expected-project-ref xxcofgrqofonjqrckkze to verify the recorded baseline source and replay gate.

**Never apply these seven reconstructed files to the existing canonical DANG project.** Their versions are already recorded in that project's migration ledger. The files are for clean-install reconstruction and disposable replay, not for re-running DDL on the live project.

The later feature migrations remain separate source artifacts. Passing the seven-file baseline replay does not by itself prove that every later feature migration is deployable or that production deployment is approved.
