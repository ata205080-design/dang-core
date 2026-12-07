# Phase 128 — Enforce Canonical Migration Source Gate in CI

Date: 2026-11-29
Repository: ata205080-design/dang-core
Working branch: feature/operation-ledger-outbox

## Finding

The Python Quality workflow invoked `scripts/check_migration_baseline.py` without `--strict`. The checker reports missing applied baseline SQL sources but returns exit code 0 in non-strict mode. Therefore, the workflow step named as a canonical baseline check did not actually block later test and SQL replay steps when the seven tracked historical migration sources were absent.

## Changes

- Changed the CI step to run `python scripts/check_migration_baseline.py --strict`.
- Renamed the workflow step to `Require canonical baseline migration sources`.
- Added unit coverage proving strict mode exits non-zero when an applied baseline source is missing, while non-strict mode retains its reporting-only behavior.

## Safety effect

CI now stops before the later PostgreSQL migration/replay steps when the exact canonical baseline sources are missing. This prevents a partial disposable database setup from being mistaken for a complete replay of the applied canonical history.

## Verification status

- Workflow YAML and the new test file were fetched back from the feature branch.
- The unit tests and workflow have not been executed successfully. The latest observed GitHub Actions run for the branch head (run ID `46304141444`) ended in failure; job `141475532858` returned `steps: null` and no job log URL. This does not identify whether the strict gate, a test, or infrastructure caused the failure.
- No claim is made that the new gate has passed.

## Explicit non-actions

- No missing SQL file was reconstructed or invented.
- No Supabase database or migration history was changed.
- No production migration, worker, scheduler, external integration provider workflow, merge, or deployment was performed.
- The `main` branch was not intentionally modified.
