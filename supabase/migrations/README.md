# Supabase Migrations

Migration files in this directory are ordered by their numeric timestamp prefix.

## Important

The canonical DANG Supabase project already has seven applied baseline migrations, but their original SQL source files are not yet present in this repository. See [Database Migration Reconciliation](../../docs/database/migration-reconciliation.md).

The execution-persistence migrations currently in this directory are source-only and have not been applied to the canonical project. Do not apply them until the exact baseline SQL has been recovered and the complete chain has passed disposable-database and staging validation.

Never create replacement baseline SQL by guessing from the current live schema.
