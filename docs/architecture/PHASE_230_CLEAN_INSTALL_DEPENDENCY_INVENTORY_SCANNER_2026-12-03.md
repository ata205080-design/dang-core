# Phase 230 — Clean-Install Dependency Inventory Scanner

Date: 2026-12-03
Repository: `ata205080-design/dang-core`
Branch: `feature/firebase-gemini-chat-first`
Reviewed head: `ef82557df5182eabdba38fbac2d81b1532a88db7`

## Implemented

Added `scripts/audit_clean_install_dependencies.py` and focused tests. The scanner reads the active timestamped SQL migration files and emits a source-linked heuristic inventory of:

- Relation identifiers appearing in table DDL, foreign keys, indexes, triggers, policies, and SQL relation references.
- Function definitions and qualified call-like references.
- Extension declarations.
- Roles appearing in GRANT/REVOKE statements.
- References into special schemas such as `auth`, `storage`, `extensions`, and `private`.

The Python Quality workflow now runs the scanner after the migration baseline checker. The output explicitly labels the inventory heuristic; it is not a SQL parser and does not replace manual review of dynamic SQL, function bodies, effective privileges, RLS semantics, triggers, or Supabase-managed prerequisites.

## Inventory result

On the reviewed head, CI reported:

| Inventory item | Count |
|---|---:|
| Active timestamped feature migrations scanned | 53 |
| Relation identifiers | 128 |
| Function definitions | 70 |
| Qualified function-call references | 118 |
| Special-schema references | 14 |

The scanner found no `CREATE EXTENSION` statements in the active feature migration files. Role references include `anon`, `authenticated`, `public`, and `service_role`.

These counts are inventory signals, not counts of unique baseline objects or proof that the dependency graph is complete.

## Test and CI evidence

All four workflows passed on `ef82557df5182eabdba38fbac2d81b1532a88db7`:

| Workflow | Run ID | Result |
|---|---:|---|
| Python Quality | 47149493132 | success |
| Google Play RTDN Ordering SQL | 47149493139 | success |
| Durable Run PostgreSQL Contract | 47149508879 | success |
| Squid Egress Proxy Runtime | 47149508894 | success |

Python Quality reported:
- 1,184 tests passed.
- 85 SQL contract tests passed.
- Ruff: all checks passed.
- All 53 active migration filenames and timestamps validated.

## Limits and next step

The scanner does not yet distinguish baseline-owned prerequisite objects from feature-owned objects created in the 53 migrations. That distinction is required to build the authoritative clean-install bootstrap.

Next phase must separate:
1. Tables/functions created by active feature migrations.
2. Objects altered or referenced by those migrations but expected to pre-exist.
3. Supabase-managed objects that must be provisioned by the platform/test harness and must not be created by the application baseline.
4. Privilege, RLS, trigger, extension, and default-privilege requirements.

The deployment baseline remains `not_ready`. No baseline SQL or bootstrap runner was created or applied. No live database, deployment, or PR merge was changed.

## Gate

**Phase 230 scanner implementation and CI: PASS.**
**Authoritative baseline dependency matrix: IN PROGRESS.**
**Deployment baseline: NOT READY.**
