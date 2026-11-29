# Supabase Migrations

Migration files in this directory are ordered by their numeric timestamp prefix.

## Canonical baseline recovery gate

The canonical DANG Supabase project already has seven applied baseline migrations, but their exact original SQL source files are not yet present in this repository. Their authoritative versions and names are recorded in `docs/database/baseline-migrations.json` and the live comparison is documented in `docs/database/migration-reconciliation.md`.

Run `python scripts/check_migration_baseline.py` during development to print the missing-source warning. Release/deployment automation must run `python scripts/check_migration_baseline.py --strict` and stop if any source is missing.

The CI file `tests/sql/bootstrap_knowledge_schema.sql` is a deliberately minimal disposable-test fixture. It is not a production baseline, schema dump, or replacement for the original migrations.

All tracked feature migrations in this directory are source files only until separately verified in the canonical migration ledger. The migration inventory is checked dynamically; do not rely on a hard-coded file count. CI replay against a disposable PostgreSQL database does not mean those migrations were applied to production.

Never synthesize replacement baseline SQL from the current live schema. Recover the exact originals from authoritative version control or a verified backup, then replay the complete chain on disposable and staging databases before any canonical deployment.
