# Supabase Migrations

This directory contains timestamped feature migrations for the **new DANG development lineage**. The seven previously applied baseline migrations are historical audit metadata only; their SQL files are not prerequisites for new development and are not inputs to the new clean-install lineage.

## Legacy applied history: audit only

The seven legacy version/name pairs are recorded in `docs/database/baseline-migrations.json` under `legacy_applied_history`. Their execution records in the canonical Supabase migration ledger are preserved for audit. They must not be required by application runtime, test bootstrap, active migration inventory, new baseline construction, or future deployment planning.

See `docs/database/legacy-migration-history-policy.md` for the governing decision.

## New lineage and current readiness

The new lineage requires its own reviewed clean-install baseline, followed by the ordered feature migrations. The manifest currently has:

- `legacy_applied_history`: seven audit-only records;
- `active_baseline`: empty until a new authoritative baseline is designed and reviewed;
- `deployment_baseline.status`: `not_ready`.

This is intentional. Do not mark the deployment baseline ready or populate active baseline entries with placeholders.

The existing reconstructed catalog candidate at `supabase/reconstructed_baseline/catalog_candidate_2026-11-28.sql` is non-authoritative. It was generated from a read-only live catalog and intentionally omits table grants and `ALTER DEFAULT PRIVILEGES`. It is permitted only as a disposable comparison fixture; it must never be treated as the new baseline or applied to the canonical project.

## Feature migration dependencies

The feature migrations currently reference prerequisite objects such as organizations, organization memberships, agent runs, audit events, authentication users, and related keys, policies, and helper functions. The new clean-install baseline must define the intended versions of every prerequisite before the dependent feature migrations can be replayed.

The existing CI workflow applies selected feature migrations to a deliberately minimal disposable bootstrap fixture. That validates selected contracts against that fixture; it is **not** a complete clean-install replay and does not establish that the new baseline is ready.

## Validation commands and release gate

Run `python scripts/check_migration_baseline.py` during development to validate the active migration inventory and report new-lineage readiness.

Release/deployment automation must run `python scripts/check_migration_baseline.py --strict`. It must fail until a reviewed authoritative baseline is tracked and the required sources are present. A strict pass is necessary but not sufficient: the complete baseline-plus-feature chain must also replay on a fresh disposable PostgreSQL 17 database, and the resulting schema, constraints, indexes, functions, triggers, RLS policies, grants, default privileges, and Storage policies must be inspected and tested.

## Safety boundary

- No migration in this repository is thereby declared applied to canonical Supabase.
- Disposable PostgreSQL CI success is not proof of canonical deployment or schema equivalence.
- Do not modify the canonical Supabase migration ledger or delete historical audit records.
- Do not apply any migration to canonical Supabase, merge PR #7, deploy, or activate workers without explicit user authorization.
